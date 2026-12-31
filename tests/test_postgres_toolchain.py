"""Keep the three PostgreSQL images on the same tag and immutable index."""

import re
from pathlib import Path

from scripts.check_image_audit import DOCKERFILES, platform_recipe


def test_postgres_service_images_match_runtime():
    root = Path(__file__).resolve().parents[1]
    _, pins = platform_recipe("db", (root / DOCKERFILES["db"]).read_bytes())
    for name in ("ci.yml", "functional-smoke.yml"):
        workflow = (root / ".github/workflows" / name).read_text()
        service = re.findall(r"^ +image: (postgres:[^\s]+)$", workflow, re.MULTILINE)
        assert service == [pins["base"]], f"Align {name} with {DOCKERFILES['db']}"
