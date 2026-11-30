"""Public shell, PWA assets and health endpoints."""

from django.urls import path

from shift_manager import health, shell
from shift_manager.accounts import views as account_views

urlpatterns = [
    path("", shell.home, name="home"),
    path("sign-in/", account_views.sign_in, name="sign-in"),
    path("sign-in/verify/", account_views.factor, name="factor"),
    path("sign-out/", account_views.sign_out, name="sign-out"),
    path("manifest.webmanifest", shell.manifest, name="manifest"),
    path("service-worker.js", shell.worker, name="service-worker"),
    path("health/live/", health.live, name="live"),
    path("health/ready/", health.ready, name="ready"),
    *(
        path(f"assets/v1/{name}", shell.public_asset, {"name": name})
        for name in shell.PUBLIC_ASSETS
    ),
]
