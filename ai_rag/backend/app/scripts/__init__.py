"""Operator entry points, run as ``python -m app.scripts.<name>`` from ``/opt/rag/backend``.

These scripts share the application's own code paths on purpose: passwords are hashed by
``app.security``, questions are embedded by ``app.services.embeddings`` and retrieval is
exercised through ``app.services.retrieval``, so an operator command can never disagree
with what the running API does.
"""

from __future__ import annotations
