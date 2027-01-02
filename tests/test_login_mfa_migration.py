from uuid import UUID

import pytest
from django.db import connection
from django.db.migrations.exceptions import IrreversibleError
from django.db.migrations.executor import MigrationExecutor


@pytest.mark.django_db(transaction=True)
def test_login_mfa_migration_preserves_factors_and_guards_downgrade():
    previous = ("accounts", "0019_report_verification")
    current = ("accounts", "0020_login_mfa_requirement")
    executor = MigrationExecutor(connection)
    leaves = executor.loader.graph.leaf_nodes()
    try:
        executor.migrate([previous])
        apps = executor.loader.project_state([previous]).apps
        users = apps.get_model("accounts", "User").objects
        legacy = users.create(username="synthetic-legacy-factor")
        eligible = users.create(username="synthetic-no-factor")
        generation = UUID("12345678-1234-5678-1234-567812345678")
        factor = apps.get_model("accounts", "Factor").objects.create(
            user=legacy,
            encrypted_seed="synthetic-encrypted-seed",
            generation=generation,
            last_step=42,
        )

        MigrationExecutor(connection).migrate(leaves)
        apps = MigrationExecutor(connection).loader.project_state([current]).apps
        users = apps.get_model("accounts", "User").objects
        factors = apps.get_model("accounts", "Factor").objects
        assert users.get(pk=legacy.pk).login_mfa_required is True
        assert users.get(pk=eligible.pk).login_mfa_required is False
        preserved = factors.get(pk=factor.pk)
        assert (
            preserved.user_id,
            preserved.encrypted_seed,
            preserved.generation,
            preserved.last_step,
        ) == (
            legacy.pk,
            "synthetic-encrypted-seed",
            generation,
            42,
        )

        users.filter(pk=legacy.pk).update(login_mfa_required=False)
        with pytest.raises(IrreversibleError, match="discard login MFA requirements"):
            MigrationExecutor(connection).migrate([previous])
        assert factors.filter(pk=factor.pk, user_id=legacy.pk).exists()
        assert users.get(pk=legacy.pk).login_mfa_required is False

        users.filter(pk=legacy.pk).update(login_mfa_required=True)
        users.filter(pk=eligible.pk).update(login_mfa_required=True)
        with pytest.raises(IrreversibleError, match="discard login MFA requirements"):
            MigrationExecutor(connection).migrate([previous])
        assert users.get(pk=eligible.pk).login_mfa_required is True
        assert not factors.filter(user_id=eligible.pk).exists()

        users.filter(pk=eligible.pk).update(login_mfa_required=False)
        MigrationExecutor(connection).migrate([previous])
        apps = MigrationExecutor(connection).loader.project_state([previous]).apps
        assert (
            apps.get_model("accounts", "Factor")
            .objects.filter(
                pk=factor.pk, user_id=legacy.pk, encrypted_seed="synthetic-encrypted-seed"
            )
            .exists()
        )
    finally:
        MigrationExecutor(connection).migrate(leaves)


@pytest.mark.django_db(transaction=True)
def test_login_policy_history_prevents_downgrade_to_0020():
    previous = ("accounts", "0020_login_mfa_requirement")
    current = ("accounts", "0021_agent_login_policy")
    executor = MigrationExecutor(connection)
    apps = executor.loader.project_state([current]).apps
    users = apps.get_model("accounts", "User").objects
    actor = users.create(username="synthetic-policy-admin", is_superuser=True)
    subject = users.create(username="synthetic-policy-agent", assignment_revision=1)
    organization = apps.get_model("accounts", "Organization").objects.create(name="Synthetic")
    events = apps.get_model("accounts", "AgentLoginPolicyEvent").objects
    event = events.create(
        actor=actor, subject=subject, organization=organization, assignment_revision=1
    )

    with pytest.raises(IrreversibleError, match="discard login policy history"):
        executor.migrate([previous])

    assert current in MigrationExecutor(connection).loader.applied_migrations
    assert events.filter(
        pk=event.pk,
        actor_id=actor.pk,
        subject_id=subject.pk,
        organization_id=organization.pk,
        assignment_revision=1,
    ).exists()
