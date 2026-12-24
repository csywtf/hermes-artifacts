"""artifactd — self-hosted HTML artifact service for Hermes.

Two FastAPI apps in one process:
  * admin app   (internal port, e.g. 9131): bearer-token protected, full control.
  * viewer app  (public behind Caddy, e.g. 9132): serves artifact HTML, the JS
    SDK, the viewer data API, and share-link redemption.

See docs/SPEC.md for the design this implements.
"""

__version__ = "0.1.2"
