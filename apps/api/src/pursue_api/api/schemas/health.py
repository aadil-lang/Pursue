"""Pydantic schemas for health and error responses."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict


class DatabaseStatusSchema(BaseModel):
    """Database health status payload."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["ok", "error"]
    backend: Literal["sqlite", "vercel_staging", "postgres"]
    encrypted: bool


class AIProviderStatusSchema(BaseModel):
    """AI provider boundary readiness payload."""

    model_config = ConfigDict(extra="forbid")

    provider: Literal["none", "gemini"]
    configured: bool
    active: bool


class HealthResponseSchema(BaseModel):
    """Contract-aligned response schema for GET /health."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["ok", "degraded"]
    service: str
    version: str
    environment: str
    database: DatabaseStatusSchema
    ai: AIProviderStatusSchema
