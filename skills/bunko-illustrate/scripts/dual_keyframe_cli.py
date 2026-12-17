"""Offline Bunko K1/K2 and hard-surface rail recipe compiler."""
from __future__ import annotations

import argparse
import sys

from bunko_core.dual_keyframe import write_dual_keyframe_recipe
from bunko_core.schema import BunkoCompilerError


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--asset-root", required=True)
    ap.add_argument("--shot-id", required=True)
    ap.add_argument("--k1", required=True)
    ap.add_argument("--k2", required=True)
    ap.add_argument("--depth")
    ap.add_argument("--lineart")
    ap.add_argument("--orientation", choices=("landscape", "portrait"), default="landscape")
    ap.add_argument("--frame-count", type=int, default=33)
    ap.add_argument("--fps", type=int, default=24)
    ap.add_argument("--seed", type=int, default=849201442)
    ap.add_argument("--motion-prompt", default="")
    ap.add_argument("--out", required=True)
    opts = vars(ap.parse_args(argv))
    out = opts.pop("out")
    try:
        write_dual_keyframe_recipe(out, **opts)
    except (BunkoCompilerError, OSError) as exc:
        print(f"Cannot compile keyframe recipe: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
