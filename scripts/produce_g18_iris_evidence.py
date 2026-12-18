"""Export the frozen synthetic Iris wire through Bunko's real exporter."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import sys

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "skills" / "bunko-illustrate" / "scripts"))

from bunko_core.recipe_compiler import export_csrecipe
from bunko_core.schema import CompiledShotSpec

EXPECTED_SHA256 = "8d033e4c43379d8444f3da61bddd37457345cd7b8d071bb2c46e25b7ca98938f"
EXPECTED_SIZE = 3352


def iris_bytes() -> bytes:
    spec = CompiledShotSpec(
        shot_id="iris", book_id="demo", shot_type="cover", arch="illustrious",
        style_mode="full_color", tier="safe_720p", width=768, height=1024, seed=12345,
        positive_prompt="Iris, blue eyes", negative_prompt="text, watermark",
        positive_tags=[], negative_tags=[], character_ids=["iris"], prop_ids=[],
        locked_ref_images=["iris_character_sheet.png"], ref_weight=.7, palette_swatches={},
        v_prediction=True, prompt_b="soft daylight",
    )
    recipe = export_csrecipe(spec)
    recipe["workspace"]["updatedAt"] = recipe["metadata"]["exportedAt"] = "2026-12-15T00:00:00.000Z"
    raw = json.dumps(recipe, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    if (len(raw), sha256(raw).hexdigest()) != (EXPECTED_SIZE, EXPECTED_SHA256):
        raise ValueError("Frozen synthetic Iris wire changed; no output was published")
    return raw


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        raw = iris_bytes()
        # Only a new file under the caller's isolated artifact directory is supported.
        # The candidate gate owns that directory rather than publishing into a live project.
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
        fd = os.open(args.out, flags, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
    except (OSError, ValueError) as error:
        print(f"Iris export failed: {error}", file=sys.stderr)
        return 1
    print(json.dumps({"bytes": len(raw), "sha256": sha256(raw).hexdigest()}, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
