"""Write the OpenAPI contract to contracts/openapi.json (deterministic output)."""

import json
import sys
from pathlib import Path

from mockint.bootstrap.api_app import create_app
from mockint.config import Settings

DEFAULT_OUT = Path(__file__).resolve().parents[2] / "contracts" / "openapi.json"


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_OUT
    # Fixed settings: the contract must not depend on the local .env.
    app = create_app(Settings(_env_file=None))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(app.openapi(), indent=2, sort_keys=True, ensure_ascii=False) + "\n")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
