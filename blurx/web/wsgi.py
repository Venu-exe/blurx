"""WSGI entry point for production servers.

    gunicorn --bind 0.0.0.0:$PORT blurx.web.wsgi:app

The app factory reads the usual BlurX configuration (TOML file and
``BLURX_*`` environment variables), so container platforms only need to set
``PORT`` and ``BLURX_DATA_DIR``.
"""

from __future__ import annotations

from .app import create_app

app = create_app()

__all__ = ["app", "create_app"]
