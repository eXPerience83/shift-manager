"""WSGI entry point for the private health-only runtime."""

import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "shift_manager.settings")

application = get_wsgi_application()
