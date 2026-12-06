"""Allow ``python -m blurx`` to behave like the installed console script."""

from __future__ import annotations

from .cli import main

if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
