"""Health and initial identity checks with synthetic PostgreSQL data."""

from uuid import uuid4

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import Client


def test_liveness_without_database():
    response = Client().get("/health/live/")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert "no-store" in response.headers["Cache-Control"]


@pytest.mark.django_db(transaction=True)
def test_readiness_failure_is_generic(monkeypatch):
    client = Client()
    assert client.get("/health/ready/").status_code == 200
    # Close outside atomic blocks and ask the real server for a nonexistent database.
    connection.close()
    try:
        with monkeypatch.context() as settings_patch:
            settings_patch.setitem(connection.settings_dict, "NAME", f"missing_{uuid4().hex}")
            response = client.get("/health/ready/")
            assert response.status_code == 503
            assert response.json() == {"status": "unavailable"}
            assert "no-store" in response.headers["Cache-Control"]
    finally:
        connection.close()
    assert client.get("/health/ready/").status_code == 200


@pytest.mark.django_db
def test_postgresql_readiness():
    assert connection.vendor == "postgresql"
    with connection.cursor() as cursor:
        cursor.execute("SHOW server_version_num")
        assert int(cursor.fetchone()[0]) // 10000 == 19
    response = Client().get("/health/ready/")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.django_db
def test_custom_user_persistence():
    model = get_user_model()
    assert model._meta.label == "accounts.User"
    user = model.objects.create_user(username="synthetic-user")
    user.refresh_from_db()
    assert not user.has_usable_password()
    assert not user.is_staff
    assert not user.is_superuser


def test_no_public_auth_routes_and_host_validation():
    client = Client()
    assert client.get("/admin/").status_code == 404
    assert client.get("/accounts/login/").status_code == 404
    assert (
        client.get("/health/live/", headers={"host": "unknown.example.invalid"}).status_code == 400
    )
    assert client.post("/health/live/").status_code == 405
