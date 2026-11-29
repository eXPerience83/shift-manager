"""Fail-closed environment contract for the initial application bootstrap."""

import ipaddress
import re
from collections.abc import Mapping
from dataclasses import dataclass, field


class ConfigurationError(ValueError):
    """A required setting is missing or invalid; never include its value."""


def _required(env: Mapping[str, str], name: str) -> str:
    value = env.get(name, "")
    if not value.strip() or any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ConfigurationError(f"Missing or invalid setting: {name}")
    return value


def _hostname(value: str) -> bool:
    if len(value) > 253:
        return False
    return all(
        re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label) is not None
        for label in value.split(".")
    )


def _allowed_host(value: str) -> bool:
    if value.startswith("[") and value.endswith("]"):
        try:
            return (
                isinstance(ipaddress.ip_address(value[1:-1]), ipaddress.IPv6Address)
                and "%" not in value
            )
        except ValueError:
            return False
    return _hostname(value)


@dataclass(frozen=True)
class BootstrapConfig:
    secret_key: str = field(repr=False)
    allowed_hosts: tuple[str, ...]
    db_name: str
    db_user: str
    db_password: str = field(repr=False)
    db_host: str
    db_port: int


def load_config(env: Mapping[str, str]) -> BootstrapConfig:
    """Require explicit secrets, exact allowed hosts and a TCP database endpoint."""
    secret = _required(env, "SHIFT_MANAGER_SECRET_KEY")
    if len(secret) < 50:
        raise ConfigurationError(
            "Invalid setting: SHIFT_MANAGER_SECRET_KEY (minimum 50 characters)"
        )
    hosts = tuple(
        host.strip().lower() for host in _required(env, "SHIFT_MANAGER_ALLOWED_HOSTS").split(",")
    )
    if not all(_allowed_host(host) for host in hosts) or len(set(hosts)) != len(hosts):
        raise ConfigurationError(
            "Invalid setting: SHIFT_MANAGER_ALLOWED_HOSTS (exact unique hosts required)"
        )
    db_host = _required(env, "SHIFT_MANAGER_DB_HOST")
    if not _hostname(db_host):
        raise ConfigurationError(
            "Invalid setting: SHIFT_MANAGER_DB_HOST (TCP hostname or IPv4 required)"
        )
    port = _required(env, "SHIFT_MANAGER_DB_PORT")
    if re.fullmatch(r"[0-9]{1,5}", port) is None or not 1 <= int(port) <= 65535:
        raise ConfigurationError("Invalid setting: SHIFT_MANAGER_DB_PORT")
    return BootstrapConfig(
        secret_key=secret,
        allowed_hosts=hosts,
        db_name=_required(env, "SHIFT_MANAGER_DB_NAME"),
        db_user=_required(env, "SHIFT_MANAGER_DB_USER"),
        db_password=_required(env, "SHIFT_MANAGER_DB_PASSWORD"),
        db_host=db_host,
        db_port=int(port),
    )
