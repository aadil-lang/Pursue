"""Vercel Python ASGI entrypoint configured for hosted Neon PostgreSQL mode."""

from __future__ import annotations

import os

# Enforce hosted production/preview PostgreSQL defaults unless explicitly overridden.
os.environ.setdefault("PURSUE_RUNTIME_MODE", "hosted_postgres")
os.environ.setdefault("PURSUE_ENV", "production")

from pursue_api.core.config import Settings  # noqa: E402
from pursue_api.main import create_app  # noqa: E402

app = create_app(settings=Settings())
