"""Unit and rotation tests for EnvKeyringKMSProvider."""

from __future__ import annotations

import base64
import json
import logging
import os

import pytest

from pursue_api.core.exceptions import ConfigurationError, KMSDecryptionError
from pursue_api.integrations.kms.env_keyring import (
    EnvKeyringKMSProvider,
    parse_master_encryption_keys,
)


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii")


def test_parse_master_encryption_keys_supports_json_delimited_hex_and_base64() -> None:
    k1 = os.urandom(32)
    k2 = os.urandom(32)
    k3 = os.urandom(32)

    parsed_pairs = parse_master_encryption_keys(
        f"v1:{_b64(k1)},v2={k2.hex()};v3:{base64.b64encode(k3).decode('ascii').rstrip('=')}"
    )
    assert parsed_pairs == {"v1": k1, "v2": k2, "v3": k3}

    parsed_json = parse_master_encryption_keys(json.dumps({"v1": _b64(k1), "v2": k2.hex()}))
    assert parsed_json == {"v1": k1, "v2": k2}


def test_env_keyring_validation_rejects_invalid_and_missing_keys_without_leaking_secrets() -> None:
    short_b64 = base64.b64encode(b"short-key-16byte").decode("ascii")
    zeros_hex = "00" * 32
    valid_k1 = os.urandom(32)
    valid_b64 = _b64(valid_k1)

    with pytest.raises(ConfigurationError):
        parse_master_encryption_keys("")

    with pytest.raises(ConfigurationError):
        parse_master_encryption_keys(f"v1:{short_b64}")

    with pytest.raises(ConfigurationError):
        parse_master_encryption_keys(f"v1:{zeros_hex}")

    with pytest.raises(ConfigurationError) as bad_enc:
        parse_master_encryption_keys("v1:not@@valid@@base64secret!!")
    assert "not@@valid" not in str(bad_enc.value)

    with pytest.raises(ConfigurationError):
        parse_master_encryption_keys(f"v1:{valid_b64},v1:{_b64(os.urandom(32))}")

    with pytest.raises(ConfigurationError):
        EnvKeyringKMSProvider(keys_spec=f"v1:{valid_b64}", active_key_version="v2")


def test_env_keyring_wrap_unwrap_rotation_aad_and_tamper_protection(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    k1 = os.urandom(32)
    k2 = os.urandom(32)
    dek_a = os.urandom(32)
    dek_b = os.urandom(32)
    ctx_a = {"tenant_id": "11111111-1111-4111-8111-111111111111", "key_version": "1"}
    ctx_other = {"tenant_id": "22222222-2222-4222-8222-222222222222", "key_version": "1"}

    provider_v1 = EnvKeyringKMSProvider(
        keys_spec=f"v1:{_b64(k1)}",
        active_key_version="v1",
    )
    assert provider_v1.provider_name == "env_keyring"
    assert provider_v1.health_check() is True
    assert _b64(k1) not in repr(provider_v1)

    wrapped_v1 = provider_v1.wrap_dek(plaintext_dek=dek_a, encryption_context=ctx_a)
    assert wrapped_v1.kms_provider == "env_keyring"
    assert wrapped_v1.kms_key_version == "v1"
    assert wrapped_v1.wrapping_algorithm == "AES_256_GCM"

    unwrapped_a, resolved_kv = provider_v1.unwrap_dek(
        wrapped_dek=wrapped_v1.wrapped_dek,
        encryption_context=ctx_a,
    )
    assert unwrapped_a == dek_a
    assert resolved_kv == "v1"

    # AAD context mismatch fails closed
    with pytest.raises(KMSDecryptionError):
        provider_v1.unwrap_dek(wrapped_dek=wrapped_v1.wrapped_dek, encryption_context=ctx_other)

    # Bit-flip tampering fails GCM authentication
    tampered = bytearray(wrapped_v1.wrapped_dek)
    tampered[-1] ^= 0xFF
    with pytest.raises(KMSDecryptionError):
        provider_v1.unwrap_dek(wrapped_dek=bytes(tampered), encryption_context=ctx_a)

    # Key rotation: v2 active, v1 retained for decrypting historical wrapped DEKs
    provider_v2 = EnvKeyringKMSProvider(
        keys_spec=f"v1:{_b64(k1)},v2:{_b64(k2)}",
        active_key_version="v2",
    )
    wrapped_v2 = provider_v2.wrap_dek(plaintext_dek=dek_b, encryption_context=ctx_a)
    assert wrapped_v2.kms_key_version == "v2"

    # Both v1 and v2 wrapped DEKs unwrap cleanly on provider_v2
    assert provider_v2.unwrap_dek(wrapped_dek=wrapped_v1.wrapped_dek, encryption_context=ctx_a) == (dek_a, "v1")
    assert provider_v2.unwrap_dek(wrapped_dek=wrapped_v2.wrapped_dek, encryption_context=ctx_a) == (dek_b, "v2")

    # Dropping retired v1 causes v1 DEKs to fail closed while v2 remains healthy
    provider_v2_only = EnvKeyringKMSProvider(
        keys_spec=f"v2:{_b64(k2)}",
        active_key_version="v2",
    )
    with pytest.raises(KMSDecryptionError):
        provider_v2_only.unwrap_dek(wrapped_dek=wrapped_v1.wrapped_dek, encryption_context=ctx_a)
    assert provider_v2_only.unwrap_dek(wrapped_dek=wrapped_v2.wrapped_dek, encryption_context=ctx_a) == (dek_b, "v2")

    combined_logs = "\n".join(r.getMessage() for r in caplog.records)
    assert _b64(k1) not in combined_logs
    assert _b64(k2) not in combined_logs
    assert _b64(dek_a) not in combined_logs
    assert _b64(dek_b) not in combined_logs
