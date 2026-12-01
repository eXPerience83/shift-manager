"""Test the production command's trusted proxy configuration."""

import runpy

import pytest
from gunicorn.config import Config


@pytest.mark.parametrize(("peer", "expected"), [("", []), ("192.0.2.1", ["192.0.2.1"])])
def test_gunicorn_trusts_only_the_configured_peer(monkeypatch, peer, expected):
    monkeypatch.setenv("SHIFT_MANAGER_TRUSTED_PROXY", peer)
    module = runpy.run_module("shift_manager.gunicorn_config")
    config = Config()
    for setting in ("forwarded_allow_ips", "secure_scheme_headers", "forwarder_headers"):
        config.set(setting, module[setting])
    assert config.forwarded_allow_ips == expected
    assert config.secure_scheme_headers == {"X-FORWARDED-PROTO": "https"}
    assert config.forwarder_headers == []


@pytest.mark.parametrize("peer", ["*", "192.0.2.0/24", "192.0.2.1,192.0.2.2", "proxy"])
def test_wildcard_or_ambiguous_proxy_peer_is_rejected(monkeypatch, peer):
    monkeypatch.setenv("SHIFT_MANAGER_TRUSTED_PROXY", peer)
    with pytest.raises(ValueError):
        runpy.run_module("shift_manager.gunicorn_config")
