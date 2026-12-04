"""Pydantic schemas for local API session status, rotation, and invalidation."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict


class LocalSessionStatusResponseSchema(BaseModel):
    """Status of the local API bearer session (never exposes session secret)."""

    model_config = ConfigDict(extra="forbid")

    authenticated: bool
    status: Literal["active", "invalidated"]
    storage: Literal["os_keyring", "in_memory", "env"]
    owner_partition: str
    rotated: bool = False
    invalidated: bool = False
