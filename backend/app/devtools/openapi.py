"""Write the API's OpenAPI document (input for the generated TypeScript client)."""

from __future__ import annotations

import json
from pathlib import Path

from app.core.settings import REPO_ROOT, Settings
from app.main import create_app

DEFAULT_OUT = REPO_ROOT / "docs" / "api" / "openapi.json"


def run(out: Path = DEFAULT_OUT) -> int:
    app = create_app(Settings(_env_file=None))  # no secrets needed
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(app.openapi(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {out.relative_to(REPO_ROOT)}")
    return 0
