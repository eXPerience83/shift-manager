"""Private-test Django settings for the application shell and health endpoints."""

import os
import tomllib
from pathlib import Path

from shift_manager.bootstrap_config import load_config

config = load_config(os.environ)

SECRET_KEY = config.secret_key
MFA_KEY = os.environ.get("SHIFT_MANAGER_MFA_KEY", "")
RECOVERY_PROFILE = os.environ.get("SHIFT_MANAGER_RECOVERY_PROFILE", "protected")
RECOVERY_ID = os.environ.get("SHIFT_MANAGER_RECOVERY_ID", "")
QUEUE_DIAGNOSTICS = os.environ.get("SHIFT_MANAGER_QUEUE_DIAGNOSTICS") == "1"
VISIT_PRIVACY_JOURNAL = os.environ.get("SHIFT_MANAGER_VISIT_PRIVACY_JOURNAL", "")
VISIT_PRIVACY_JOURNAL_ID = os.environ.get("SHIFT_MANAGER_VISIT_PRIVACY_JOURNAL_ID", "")
VISIT_PRIVACY_MIN_REVISION = os.environ.get("SHIFT_MANAGER_VISIT_PRIVACY_MIN_REVISION", "")
VISIT_PRIVACY_CORRECTION_KEY = os.environ.get("SHIFT_MANAGER_VISIT_PRIVACY_CORRECTION_KEY", "")
VISIT_PRIVACY_DAILY_ENABLED = os.environ.get("SHIFT_MANAGER_VISIT_PRIVACY_DAILY_ENABLED") == "1"
SESSION_COOKIE_SECURE = True
SESSION_COOKIE_AGE = 8 * 60 * 60
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
CSRF_COOKIE_SECURE = True
LOGIN_URL = "sign-in"
DEBUG = False
ALLOWED_HOSTS = list(config.allowed_hosts)
ROOT_URLCONF = "shift_manager.urls"
WSGI_APPLICATION = "shift_manager.wsgi.application"

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "shift_manager.accounts",
    "shift_manager.queue",
]
MIDDLEWARE = [
    "shift_manager.error_reporting.private_post_reports",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "shift_manager.health.RecoveryGateMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "shift_manager.accounts.sessions.MFASessionMiddleware",
]
X_FRAME_OPTIONS = "DENY"
DEFAULT_EXCEPTION_REPORTER_FILTER = "shift_manager.error_reporting.PrivatePostReporterFilter"
AUTH_USER_MODEL = "accounts.User"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
USE_TZ = True
TIME_ZONE = "UTC"
LANGUAGE_CODE = "en"
LANGUAGES = [("en", "English"), ("es", "Español")]
LANGUAGE_COOKIE_SECURE = True
LANGUAGE_COOKIE_SAMESITE = "Lax"
LOCALE_PATHS = [Path(__file__).with_name("locale")]
with (Path(__file__).parents[2] / "pyproject.toml").open("rb") as metadata:
    APP_VERSION = tomllib.load(metadata)["project"]["version"]

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": config.db_name,
        "USER": config.db_user,
        "PASSWORD": config.db_password,
        "HOST": config.db_host,
        "PORT": config.db_port,
        "CONN_MAX_AGE": 0,
        "OPTIONS": {
            "connect_timeout": 3,
            "options": "-c statement_timeout=3000",
        },
    },
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [os.path.join(os.path.dirname(__file__), "pwa")],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "shift_manager.shell.site_metadata",
            ],
        },
    },
]
