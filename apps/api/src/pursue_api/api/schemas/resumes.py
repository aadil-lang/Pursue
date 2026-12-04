"""Pydantic schemas for resume ingestion responses."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict


class ResumeMetadataSchema(BaseModel):
    """Basic document metadata extracted locally when available."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = None
    author: str | None = None
    subject: str | None = None
    creator: str | None = None


class ResumeExtractionResponseSchema(BaseModel):
    """Contract-aligned response schema for POST /api/v1/resumes/extract."""

    model_config = ConfigDict(extra="forbid")

    extraction_id: str
    filename: str
    document_type: Literal["pdf", "docx"]
    extracted_text: str
    character_count: int
    page_count: int | None
    status: Literal["EXTRACTED", "OCR_REQUIRED"]
    warnings: list[str]
    metadata: ResumeMetadataSchema | None
