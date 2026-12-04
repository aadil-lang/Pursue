"""Vercel Python ASGI entrypoint for Phase 2 Step P2-00 staging verification."""

from __future__ import annotations

import os

# Enforce hosted staging defaults unless explicitly overridden by Vercel environment.
os.environ.setdefault("PURSUE_RUNTIME_MODE", "vercel_staging")
os.environ.setdefault("PURSUE_ENV", "production")

from pursue_api.core.config import Settings  # noqa: E402
from pursue_api.main import create_app  # noqa: E402

app = create_app(settings=Settings())
