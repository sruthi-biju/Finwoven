"""Write the JSON Schemas of every source data contract (docs/contracts/contracts.schema.json)."""

from __future__ import annotations

import json
from pathlib import Path

from app.core.settings import REPO_ROOT
from app.ingestion.contracts import json_schemas

DEFAULT_OUT = REPO_ROOT / "docs" / "contracts" / "contracts.schema.json"


def render() -> str:
    return json.dumps(json_schemas(), indent=2, sort_keys=True) + "\n"


def run(out: Path = DEFAULT_OUT, *, check: bool = False) -> int:
    text = render()
    if check:
        current = out.read_text(encoding="utf-8") if out.exists() else ""
        if current != text:
            print(f"{out} is out of date: run python scripts/dev.py contracts")
            return 1
        print(f"{out.name} is current")
        return 0
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(f"wrote {out}")
    return 0
