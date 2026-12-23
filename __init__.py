"""hermes-artifacts — Hermes plugin: publish HTML artifacts to a self-hosted artifactd service.

The plugin has three halves that share one repository:
  * agent tools (``tools.py``) registered here via ``register(ctx)``,
  * a dashboard/desktop backend router (``dashboard/plugin_api.py``) mounted at
    ``/api/plugins/hermes-artifacts/``,
  * a Desktop app page (``desktop/plugin.js``) under the "Artifacts" route.
"""

from __future__ import annotations

try:  # normal package import (Hermes plugin loader)
    from .tools import register_tools
except ImportError:  # loaded as a bare top-level module by test tooling
    import os
    import sys

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from tools import register_tools  # type: ignore


def register(ctx) -> None:
    register_tools(ctx)


__all__ = ["register", "register_tools"]
