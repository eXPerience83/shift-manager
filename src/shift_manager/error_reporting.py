"""Extend Django's report filtering for views that mark all POST data private."""

from django.views.debug import SafeExceptionReporterFilter
from django.views.decorators.debug import sensitive_post_parameters


def private_post_reports(get_response):
    """Mark POSTs before session or other middleware can fail."""
    get_private_response = sensitive_post_parameters()(get_response)

    def middleware(request):
        if request.method == "POST":
            return get_private_response(request)
        return get_response(request)

    return middleware


class PrivatePostReporterFilter(SafeExceptionReporterFilter):
    def get_traceback_frame_variables(self, request, tb_frame):
        if (
            self.is_active(request)
            and getattr(request, "sensitive_post_parameters", None) == "__ALL__"
        ):
            # A nested Django decorator can mask only specific names even when
            # the request's credential was passed to its callees under another name.
            return dict.fromkeys(tb_frame.f_locals, self.cleansed_substitute).items()
        return super().get_traceback_frame_variables(request, tb_frame)
