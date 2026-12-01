"""Test the runtime command's trusted proxy configuration."""

import runpy

import pytest
from gunicorn.config import Config


@pytest.mark.parametrize(
    ("enabled", "expected"),
    [
        ("", ["0.0.0.0:8000"]),
        ("1", ["0.0.0.0:8000", "unix:/run/shift-manager-proxy/app.sock"]),
    ],
)
def test_only_permissioned_socket_supports_forwarding(monkeypatch, enabled, expected):
    monkeypatch.setenv("SHIFT_MANAGER_USE_PROXY_SOCKET", enabled)
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "*")
    module = runpy.run_module("shift_manager.gunicorn_config")
    config = Config()
    for setting in (
        "bind",
        "forwarded_allow_ips",
        "secure_scheme_headers",
        "forwarder_headers",
        "umask",
    ):
        config.set(setting, module[setting])
    assert config.bind == expected
    assert config.forwarded_allow_ips == []
    assert config.secure_scheme_headers == {"X-FORWARDED-PROTO": "https"}
    assert config.forwarder_headers == []
    assert config.umask == 0o007
