#!/usr/bin/env python3
"""Single-source volume weaver — CLI and import compatibility; implementation lives in bunko_core."""
from bunko_core.epub_weaver import *  # noqa: F401,F403

if __name__ == "__main__":
    raise SystemExit(main())
