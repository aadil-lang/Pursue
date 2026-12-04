"""Tests for structured JSON logging and sensitive field redaction."""

from __future__ import annotations

import json
import logging

from pursue_api.core.logging import (
    REDACTED,
    JsonFormatter,
    SensitiveDataFilter,
    request_id_ctx,
)


def test_json_formatter_emits_structured_payload_and_redacts_pii() -> None:
    formatter = JsonFormatter()
    data_filter = SensitiveDataFilter()

    token = request_id_ctx.set("req-log-42")
    try:
        record = logging.LogRecord(
            name="pursue_api.test",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="Candidate event recorded.",
            args=(),
            exc_info=None,
        )
        record.resume_text = "Jane Doe Senior Engineer..."
        record.extracted_text = "Confidential work history"
        record.original_filename = "jane_doe_cv.pdf"
        record.ai_prompt = "Summarize candidate skills"
        record.api_key = "AIzaSySecretKey"
        record.nested = {
            "email": "jane@example.com",
            "filename": "jane_doe_cv.pdf",
            "safe_metric": 42,
        }
        record.safe_field = "ok"

        assert data_filter.filter(record) is True
        raw_json = formatter.format(record)
    finally:
        request_id_ctx.reset(token)

    parsed = json.loads(raw_json)
    assert parsed["level"] == "INFO"
    assert parsed["logger"] == "pursue_api.test"
    assert parsed["message"] == "Candidate event recorded."
    assert parsed["request_id"] == "req-log-42"

    extra = parsed["extra"]
    assert extra["resume_text"] == REDACTED
    assert extra["extracted_text"] == REDACTED
    assert extra["original_filename"] == REDACTED
    assert extra["ai_prompt"] == REDACTED
    assert extra["api_key"] == REDACTED
    assert extra["nested"]["email"] == REDACTED
    assert extra["nested"]["filename"] == REDACTED
    assert extra["nested"]["safe_metric"] == 42
    assert extra["safe_field"] == "ok"

    assert "Jane Doe" not in raw_json
    assert "Confidential work history" not in raw_json
    assert "jane_doe_cv.pdf" not in raw_json
    assert "Summarize candidate skills" not in raw_json
    assert "AIzaSySecretKey" not in raw_json
    assert "jane@example.com" not in raw_json
