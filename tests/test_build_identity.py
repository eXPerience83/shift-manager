import json

import pytest

from shift_manager.build_identity import installed_identity


@pytest.mark.parametrize(
    ("metadata", "expected"),
    [
        ({"revision": "a" * 40, "channel": "ci"}, True),
        ({"revision": "a" * 7, "channel": "ci"}, False),
        ({"revision": "a" * 40, "channel": "unknown"}, False),
        ({"revision": "a" * 40, "channel": []}, False),
        ([], False),
    ],
)
def test_installed_identity_requires_valid_packaged_metadata(tmp_path, metadata, expected):
    identity = tmp_path / "identity.json"
    assert installed_identity(identity) is None
    identity.write_text("{", encoding="utf-8")
    assert installed_identity(identity) is None
    identity.write_text(json.dumps(metadata), encoding="utf-8")
    assert installed_identity(identity) == (metadata if expected else None)
