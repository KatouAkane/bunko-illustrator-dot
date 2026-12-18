#!/usr/bin/env python3
"""Serial Comfy runner — CLI and import compatibility; implementation lives in bunko_core."""
from bunko_core.runner import *  # noqa: F401,F403

if __name__ == "__main__":
    raise SystemExit(main())
