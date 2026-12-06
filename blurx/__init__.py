"""BlurX: image-based text and source-code restoration.

Public entry points are intentionally small. See :mod:`blurx.pipeline` for the
orchestrator and :mod:`blurx.web.app` for the local web UI.
"""

from __future__ import annotations

from .version import TAGLINE, TOOL_NAME, __version__

__all__ = ["TOOL_NAME", "TAGLINE", "__version__"]
