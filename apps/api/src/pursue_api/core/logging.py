"""Structured JSON logging with redaction of sensitive candidate and secret fields."""

from __future__ import annotations

import json
import logging
import sys
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any

REDACTED = "[REDACTED]"

request_id_ctx: ContextVar[str | None] = ContextVar("pursue_request_id", default=None)

SENSITIVE_KEYS: frozenset[str] = frozenset(
    {
        "address",
        "ai_prompt",
        "answer_text",
        "api_key",
        "api_session_token",
        "author",
        "authorization",
        "bearer",
        "candidate",
        "candidate_profile",
        "candidate_response",
        "cipher_key",
        "claim",
        "clarification_note",
        "coaching_feedback",
        "compensation",
        "cookie",
        "cover_letter",
        "database_key",
        "db_key",
        "document_content",
        "email",
        "encryption_key",
        "excerpt",
        "explanation",
        "extracted_text",
        "feedback_note",
        "feedback_summary",
        "file_content",
        "filename",
        "gemini_api_key",
        "interview_answer",
        "metadata",
        "missing_information",
        "model_response",
        "note",
        "original_filename",
        "outbound_text",
        "passphrase",
        "password",
        "personal_info",
        "phone",
        "phone_number",
        "profile",
        "profile_json",
        "prompt",
        "proposed_value",
        "question_prompt",
        "resolution_note",
        "resume",
        "resume_content",
        "resume_text",
        "secret",
        "source_text",
        "ssn",
        "suggestions",
        "summary",
        "supporting_excerpt",
        "system_prompt",
        "tailored_text",
        "original_resume_text",
        "token",
        "access_token",
        "refresh_token",
    }
)

_STANDARD_RECORD_ATTRS: frozenset[str] = frozenset(
    {
        "args",
        "asctime",
        "created",
        "exc_info",
        "exc_text",
        "filename",
        "funcName",
        "levelname",
        "levelno",
        "lineno",
        "module",
        "msecs",
        "message",
        "msg",
        "name",
        "pathname",
        "process",
        "processName",
        "relativeCreated",
        "stack_info",
        "thread",
        "threadName",
        "taskName",
    }
)


def _is_sensitive_key(key: str) -> bool:
    normalized = key.strip().lower()
    if normalized in SENSITIVE_KEYS:
        return True
    return any(
        marker in normalized
        for marker in (
            "resume",
            "prompt",
            "secret",
            "password",
            "token",
            "api_key",
            "extracted_text",
            "filename",
            "outbound_text",
            "source_text",
        )
    )


def sanitize_value(value: Any) -> Any:
    """Recursively redact sensitive keys inside structured log metadata."""
    if isinstance(value, dict):
        sanitized: dict[str, Any] = {}
        for k, v in value.items():
            key_str = str(k)
            if _is_sensitive_key(key_str):
                sanitized[key_str] = REDACTED
            else:
                sanitized[key_str] = sanitize_value(v)
        return sanitized
    if isinstance(value, (list, tuple)):
        return [sanitize_value(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


class SensitiveDataFilter(logging.Filter):
    """Logging filter that attaches request correlation IDs and redacts sensitive fields."""

    def filter(self, record: logging.LogRecord) -> bool:
        if not hasattr(record, "request_id"):
            record.request_id = request_id_ctx.get()

        for attr_name in list(vars(record).keys()):
            if attr_name in _STANDARD_RECORD_ATTRS or attr_name == "request_id":
                continue
            attr_value = getattr(record, attr_name)
            if _is_sensitive_key(attr_name):
                setattr(record, attr_name, REDACTED)
            else:
                setattr(record, attr_name, sanitize_value(attr_value))

        return True


class JsonFormatter(logging.Formatter):
    """Formats log records as single-line JSON without emitting sensitive candidate data."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id", None),
        }

        extra_fields: dict[str, Any] = {}
        for attr_name, attr_value in vars(record).items():
            if attr_name in _STANDARD_RECORD_ATTRS or attr_name == "request_id":
                continue
            if _is_sensitive_key(attr_name):
                extra_fields[attr_name] = REDACTED
            else:
                extra_fields[attr_name] = sanitize_value(attr_value)

        if extra_fields:
            payload["extra"] = extra_fields

        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)

        return json.dumps(payload, ensure_ascii=True, separators=(",", ":"))


def configure_logging(level: str = "INFO") -> None:
    """Configure structured JSON logging on the `pursue_api` namespace."""
    logger = logging.getLogger("pursue_api")
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    logger.propagate = False

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    handler.addFilter(SensitiveDataFilter())

    logger.handlers.clear()
    logger.addHandler(handler)
