"""Compare a generated OpenAPI document with the checked-in contract.

JSON object key order is not part of the OpenAPI contract. Compare parsed JSON
values so harmless key-order changes from framework/Pydantic serialization do
not fail CI, while real schema differences still produce a readable diff.
"""

import argparse
import difflib
import json
from pathlib import Path
from typing import Any


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"Unable to read valid JSON from {path}: {exc}") from exc


def _canonical_lines(value: Any) -> list[str]:
    return json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False).splitlines()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("committed", type=Path, help="checked-in OpenAPI JSON")
    parser.add_argument("generated", type=Path, help="OpenAPI JSON generated from the app")
    args = parser.parse_args()

    committed = _read_json(args.committed)
    generated = _read_json(args.generated)
    if committed == generated:
        print("OpenAPI contract matches the live application.")
        return 0

    diff = difflib.unified_diff(
        _canonical_lines(committed),
        _canonical_lines(generated),
        fromfile=str(args.committed),
        tofile=str(args.generated),
        lineterm="",
    )
    print("OpenAPI contract drift detected:")
    print("\n".join(diff))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
