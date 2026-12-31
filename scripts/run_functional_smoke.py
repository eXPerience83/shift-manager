"""Run an authenticated browser regression against a disposable local database."""

import argparse
import ipaddress
import os
import secrets
import shutil
import ssl
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.error import URLError
from urllib.request import HTTPSHandler, ProxyHandler, build_opener
from zoneinfo import ZoneInfo

import django
from cryptography import x509
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID


def certificates(directory):
    now = datetime.now(UTC)
    issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Shift synthetic smoke CA")])
    host = ipaddress.IPv4Address("127.0.0.1")
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, str(host))])
    ca_key = ec.generate_private_key(ec.SECP256R1())
    server_key = ec.generate_private_key(ec.SECP256R1())

    def builder(name, key):
        return (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(issuer)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=5))
            .not_valid_after(now + timedelta(hours=1))
        )

    issuer_key = x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key())
    ca = (
        builder(issuer, ca_key)
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(issuer_key, critical=False)
        .add_extension(
            x509.KeyUsage(False, False, False, False, False, True, True, False, False),
            critical=True,
        )
        .sign(ca_key, hashes.SHA256())
    )
    server = (
        builder(subject, server_key)
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(host)]), critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_subject_key_identifier(issuer_key),
            critical=False,
        )
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    (directory / "ca.pem").write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    (directory / "server.pem").write_bytes(server.public_bytes(serialization.Encoding.PEM))
    (directory / "server.key").write_bytes(
        server_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )


def seed(profile):
    from django.core.management import call_command
    from django.db import connection

    from shift_manager.accounts.factors import enroll
    from shift_manager.accounts.models import Location, LocationGrant, User
    from shift_manager.queue.models import (
        Interaction,
        QueueEntry,
        ServiceCategory,
        StandaloneTask,
        StandaloneTaskDetails,
        VisitDetails,
    )

    if connection.introspection.table_names():
        raise RuntimeError("The synthetic database must be empty before migrations.")
    call_command("migrate", interactive=False, verbosity=0)
    credentials = {}
    users = []
    accounts = [("", "synthetic-main"), ("PEER_", "synthetic-peer")]
    if profile in {"focus", "admin"}:
        accounts += [
            ("STORE_ADMIN_", "synthetic-store-admin"),
            ("COORDINATOR_", "synthetic-coordinator"),
            ("PLATFORM_", "synthetic-platform-admin"),
        ]
    if profile == "admin":
        accounts.append(("SINGLE_", "synthetic-single-agent"))
    for prefix, username in accounts:
        password = secrets.token_urlsafe(24)
        user = User.objects.create_user(
            username=username,
            password=password,
            is_staff=prefix == "PLATFORM_",
            is_superuser=prefix == "PLATFORM_",
        )
        users.append(user)
        seed_value, _ = enroll(user)
        credentials.update(
            {
                f"SHIFT_SMOKE_{prefix}USERNAME": username,
                f"SHIFT_SMOKE_{prefix}PASSWORD": password,
                f"SHIFT_SMOKE_{prefix}TOTP_SEED": seed_value,
            }
        )
    call_command("seed_pilot", agent=users[0].username, locations=1, confirm_synthetic=True)
    location = Location.objects.get(name="Synthetic Store 01")
    roles = LocationGrant.Role
    grants = [(users[1], roles.AGENT)]
    if profile in {"focus", "admin"}:
        ServiceCategory.objects.create(
            organization=location.organization,
            name="Synthetic consultation with an extended category description for tablet layout",
        )
        grants.extend(
            [
                (users[0], roles.COORDINATOR),
                (users[1], roles.LOCATION_ADMIN),
                (users[2], roles.LOCATION_ADMIN),
                (users[3], roles.COORDINATOR),
            ]
        )
        if profile == "admin":
            grants.append((users[5], roles.AGENT))
            long_name = User.objects.create_user(username="synthetic-" + "longname" * 12)
            grants.append((long_name, roles.AGENT))
            for number in range(3, 35):
                Location.objects.create(
                    name=f"Synthetic Store {number:02}", organization=location.organization
                )
        other_location = Location.objects.create(
            name="Synthetic Store 02", organization=location.organization
        )
        LocationGrant.objects.create(user=users[3], location=other_location, role=roles.COORDINATOR)
    else:
        grants.append((users[0], roles.LOCATION_ADMIN))
    for user, role in grants:
        LocationGrant.objects.create(user=user, location=location, role=role)
    if profile == "admin":
        # A store-local legacy assignment without a current holder.
        for number in (1, 2):
            entry = QueueEntry.objects.create(location=location, number=number, created_by=users[0])
            Interaction.objects.create(
                entry=entry, agent=users[0], started_at=entry.arrived_at, ended_at=datetime.now(UTC)
            )
            VisitDetails.objects.create(
                entry=entry, follow_up=True, notes="Synthetic handover note", phone="+12025550123"
            )
        now = datetime.now(UTC)
        task = StandaloneTask.objects.create(
            location=location,
            created_by=users[0],
            created_at=now,
            created_on=now.astimezone(ZoneInfo(location.timezone_name)).date(),
            origin_zone=location.timezone_name,
        )
        StandaloneTaskDetails.objects.create(
            task=task, notes="Synthetic independent handover", phone="+12025550123"
        )
    return {**credentials, "SHIFT_SMOKE_LOCATION": location.name}


def run(profile):
    if os.getenv("SHIFT_MANAGER_RECOVERY_PROFILE", "synthetic") != "synthetic":
        raise RuntimeError("The functional smoke rejects protected recovery configurations.")
    if (os.getenv("SHIFT_MANAGER_DB_HOST"), os.getenv("SHIFT_MANAGER_DB_NAME")) != (
        "127.0.0.1",
        "shift_test",
    ):
        raise RuntimeError("Supply the disposable loopback shift_test database.")
    os.environ.update(
        DJANGO_SETTINGS_MODULE="shift_manager.settings",
        SHIFT_MANAGER_RECOVERY_PROFILE="synthetic",
        SHIFT_MANAGER_SECRET_KEY=secrets.token_urlsafe(48),
        SHIFT_MANAGER_MFA_KEY=Fernet.generate_key().decode(),
        SHIFT_MANAGER_ALLOWED_HOSTS="127.0.0.1",
    )
    django.setup()
    certutil = shutil.which("certutil")
    node = shutil.which("node")
    if not certutil or not node or not os.getenv("PLAYWRIGHT_BROWSERS_PATH"):
        raise RuntimeError("Provide certutil, Node.js and an explicit Playwright browser path.")
    credentials = seed(profile)
    from django.db import connection

    versions = {
        "SHIFT_SMOKE_PYTHON_VERSION": sys.version.split()[0],
        "SHIFT_SMOKE_DJANGO_VERSION": django.get_version(),
        "SHIFT_SMOKE_POSTGRES_VERSION": str(connection.pg_version),
    }
    with tempfile.TemporaryDirectory(prefix="shift-functional-") as tmp:
        directory = Path(tmp)
        certificates(directory)
        browser_env = {
            key: value
            for key, value in os.environ.items()
            if key in {"PATH", "PLAYWRIGHT_BROWSERS_PATH", "LANG"}
        }
        browser_env.update(
            HOME=tmp,
            SHIFT_SMOKE_CHROMIUM_SANDBOX="1",
        )
        nss = directory / ".pki" / "nssdb"
        nss.mkdir(parents=True)
        database = f"sql:{nss}"
        # Executables resolve from PATH. Arguments are fixed or generated locally.
        subprocess.run([certutil, "-N", "-d", database, "--empty-password"], check=True)  # noqa: S603
        origin = "https://127.0.0.1:8443"
        with subprocess.Popen(  # noqa: S603
            [
                sys.executable,
                "-m",
                "gunicorn",
                "--bind",
                "127.0.0.1:8443",
                "--certfile",
                str(directory / "server.pem"),
                "--keyfile",
                str(directory / "server.key"),
                "shift_manager.wsgi:application",
            ],
        ) as server:
            try:
                context = ssl.create_default_context(cafile=str(directory / "ca.pem"))
                client = build_opener(ProxyHandler({}), HTTPSHandler(context=context))
                for _ in range(60):
                    if server.poll() is not None:
                        raise RuntimeError("Gunicorn exited before becoming ready.")
                    try:
                        with client.open(f"{origin}/sign-in/", timeout=1):
                            break
                    except URLError as error:
                        if isinstance(error.reason, ssl.SSLCertVerificationError):
                            raise
                        time.sleep(0.25)
                else:
                    raise RuntimeError("The synthetic HTTPS listener did not become ready.")
                subprocess.run(  # noqa: S603
                    [node, "scripts/smoke_queue_browser.cjs", "--reject-untrusted"],
                    env={**browser_env, "SHIFT_SMOKE_URL": origin},
                    check=True,
                )
                subprocess.run(  # noqa: S603
                    [
                        certutil,
                        "-A",
                        "-d",
                        database,
                        "-n",
                        "Shift smoke CA",
                        "-t",
                        "C,,",
                        "-i",
                        str(directory / "ca.pem"),
                    ],
                    check=True,
                )
                print(f"HTTPS ready. Starting browser profile {profile}.", flush=True)
                subprocess.run(  # noqa: S603
                    [node, "scripts/smoke_queue_browser.cjs"],
                    env={
                        **browser_env,
                        **credentials,
                        **versions,
                        "NODE_EXTRA_CA_CERTS": str(directory / "ca.pem"),
                        "SHIFT_SMOKE_URL": origin,
                        "SHIFT_SMOKE_QUEUE_REGRESSION": profile,
                        "SHIFT_SMOKE_PYTHON": sys.executable,
                        "SHIFT_SMOKE_EVIDENCE": os.getenv("SHIFT_SMOKE_EVIDENCE", ""),
                        "SHIFT_SMOKE_SHA": os.getenv("SHIFT_SMOKE_SHA", "local"),
                    },
                    check=True,
                )
            finally:
                server.terminate()
                try:
                    server.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    server.kill()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=["focus", "transfer", "admin", "u01"])
    run(parser.parse_args().profile)
