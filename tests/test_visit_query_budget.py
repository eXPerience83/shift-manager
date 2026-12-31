"""Measure request query growth on the same authorized synthetic visit fixtures."""

from datetime import UTC, datetime

import pyotp
import pytest
from django.db import connection
from django.test import Client
from django.urls import reverse
from test_agent_mfa_policy import sign_in as password_sign_in
from test_follow_up import saved_follow_up
from test_visit_details import scenario as scenario
from test_visit_details import sign_in

from shift_manager.accounts.factors import enroll
from shift_manager.queue.standalone import create_task


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("hidden", [[], ["customer_type", "next_contact"]])
@pytest.mark.parametrize("mode", [1, 3])
def test_visit_queries_by_page_size(scenario, monkeypatch, hidden, mode):
    store, _, actor, _ = scenario
    store.organization.hidden_visit_fields = hidden
    store.organization.report_mode = mode
    store.organization.save(update_fields=["hidden_visit_fields", "report_mode"])
    now = datetime(2028, 2, 29, 11, tzinfo=UTC)
    monkeypatch.setattr("django.utils.timezone.now", lambda: now)
    if mode == 3:
        actor.set_password("Synthetic report query fixture")
        actor.save(update_fields=["password"])
        seed, recovery = enroll(actor)
        client = Client()
        assert password_sign_in(client, actor, "Synthetic report query fixture").url == reverse(
            "factor"
        )
        assert client.post(
            reverse("factor"), {"code": recovery[0], "recovery": "on"}, secure=True
        ).url == reverse("home")
        assert (
            client.post(
                reverse("verify-report", args=[store.pk]),
                {"code": pyotp.TOTP(seed).at(now)},
                secure=True,
            ).status_code
            == 302
        )
    else:
        client = sign_in(actor)
    history = reverse("my-visits", args=[store.pk])
    agenda = reverse("my-follow-up-agenda", args=[store.pk])
    report = reverse("daily-report", args=[store.pk])
    export = reverse("export-my-visits", args=[store.pk])
    day = {"day": now.date().isoformat()}
    counts = {}
    for extra_visits in (1, 24):
        for _ in range(extra_visits):
            saved_follow_up(store, actor, now, follow_up=True, next_contact=now.date())
            task = {"notes": "Synthetic delivery", "phone": "+12025550123"}
            if "next_contact" not in hidden:
                task["next_contact"] = day["day"]
            assert create_task(actor, store.pk, task)[0] is not None
        routes = [
            ("history", client.get, history, {}),
            ("pending", client.get, history, {"pending": "1"}),
            ("pending-search", client.post, history + "?pending=1", {"customer": "delivery"}),
            ("search", client.post, history, {"customer": "5550123"}),
            ("report", client.get, report, day),
            ("export", client.post, export, day),
        ]
        if "next_contact" not in hidden:
            routes.append(("agenda", client.get, agenda, day))
            routes.append(("agenda-search", client.post, agenda, {"customer": "delivery"}))
        for label, method, url, params in routes:
            count = 0

            def measure(execute, sql, params, many, context):
                nonlocal count
                count += 1
                return execute(sql, params, many, context)

            with connection.execute_wrapper(measure):
                response = method(url, params, secure=True)
            assert response.status_code == 200
            if label in {"pending", "pending-search", "agenda", "agenda-search"}:
                expected = 1 if extra_visits == 1 else 25
                if label.startswith("pending") and "next_contact" not in hidden:
                    expected = 0
                assert len(response.context["task_page"]) == expected
            counts.setdefault(label, []).append(count)
    # Compare identical routes under the same policy, not absolute middleware counts.
    for route, (one, full_page) in counts.items():
        assert full_page <= one, f"{route}: {one} queries for one visit, {full_page} for 25"
