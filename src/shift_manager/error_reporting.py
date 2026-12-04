"""Extend Django's report filtering for views that mark all POST data private."""

from django.views.debug import SafeExceptionReporterFilter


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
