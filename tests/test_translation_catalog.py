"""Check the Spanish catalog shipped to Django against its editable source."""

import ast
import gettext
import re
from collections import Counter
from pathlib import Path

CATALOG = Path(__file__).parents[1] / "src/shift_manager/locale/es/LC_MESSAGES/django"
NAMED_ARGUMENT = re.compile(r"%\((\w+)\)([a-zA-Z])")


def test_spanish_catalog_matches_compiled_messages():
    messages = {}
    fields = {}
    for line in CATALOG.with_suffix(".po").read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        key, literal = line.split(" ", 1)
        assert key in {"msgctxt", "msgid", "msgstr"} and key not in fields
        fields[key] = ast.literal_eval(literal)
        if key != "msgstr":
            continue
        name = fields["msgid"]
        if name:
            if "msgctxt" in fields:
                name = f"{fields['msgctxt']}\x04{name}"
            assert name not in messages and fields["msgstr"]
            # Reordering is valid. Dropping, renaming or changing a conversion is not.
            assert Counter(NAMED_ARGUMENT.findall(fields["msgid"])) == Counter(
                NAMED_ARGUMENT.findall(fields["msgstr"])
            ), name
            messages[name] = fields["msgstr"]
        fields.clear()
    assert not fields

    with CATALOG.with_suffix(".mo").open("rb") as binary:
        # Enumerate keys as well as translations to catch removed messages left in the MO.
        compiled = gettext.GNUTranslations(binary)._catalog
    assert {key: value for key, value in compiled.items() if key} == messages
