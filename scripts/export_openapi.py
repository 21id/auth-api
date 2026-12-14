"""Write (or check) the committed OpenAPI contract.

Usage: `uv run python scripts/export_openapi.py [--check]`.
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))  # running a script puts scripts/ on the path, not the repo root

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402

TARGET = ROOT / "openapi.json"


def main() -> int:
    schema = create_app(Settings(docs_enabled=True)).openapi()
    rendered = json.dumps(schema, indent=2, ensure_ascii=False) + "\n"
    if "--check" in sys.argv:
        if not TARGET.exists() or TARGET.read_text() != rendered:
            print("openapi.json is stale: run `mise run export-openapi`", file=sys.stderr)
            return 1
        return 0
    TARGET.write_text(rendered)
    print(f"wrote {TARGET}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
