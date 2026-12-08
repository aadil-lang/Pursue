"""Cryptographic, Cloud KMS, DEK lifecycle, and PostgreSQL integration tests for P2-02."""

from __future__ import annotations

import base64
import json
import logging
import os
import shutil
import socket
import subprocess
import time
import uuid
from datetime import datetime, timezone
from typing import Iterator
from urllib.parse import urlparse, urlunparse

import httpx
import psycopg
import pytest
from pydantic import SecretStr, ValidationError

from pursue_api.core.config import Settings
from pursue_api.core.exceptions import (
    ConfigurationError,
    EncryptionKeyAlreadyExistsError,
    EncryptionKeyCorruptedError,
    EncryptionKeyMissingError,
    EncryptionKeyRevokedError,
    KMSDecryptionError,
    KMSUnavailableError,
    PayloadDecryptionError,
)
from pursue_api.core.logging import SensitiveDataFilter
from pursue_api.core.principal import TrustedTenantPrincipal
from pursue_api.integrations.kms import (
    AWSKMSProvider,
    GCPCloudKMSProvider,
    LocalKMSEmulator,
    select_kms_provider,
)
from pursue_api.persistence.encryption import (
    DEKCache,
    EnvelopeEncryptionService,
    PayloadAAD,
    TenantKeyManager,
)
from pursue_api.persistence.postgres import PostgresStorageBoundary
from pursue_api.persistence.postgres_migrations import (
    downgrade_postgres,
    upgrade_postgres_head,
)

APP_ROLE_PASSWORD = "pursue_app_p2_02_test_pw"


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for_postgres(dsn: str, timeout_seconds: float = 45.0) -> None:
    deadline = time.monotonic() + timeout_seconds
    last_err: Exception | None = None
    while time.monotonic() < deadline:
        try:
            with psycopg.connect(dsn, connect_timeout=2) as conn:
                conn.execute("SELECT 1;")
                return
        except Exception as exc:
            last_err = exc
            time.sleep(0.5)
    raise RuntimeError(f"PostgreSQL did not become ready within {timeout_seconds}s: {last_err}")


def _with_app_role_credentials(admin_dsn: str, role_name: str, password: str) -> str:
    parsed = urlparse(admin_dsn)
    host_port = parsed.hostname or "127.0.0.1"
    if parsed.port:
        host_port = f"{host_port}:{parsed.port}"
    return urlunparse(parsed._replace(netloc=f"{role_name}:{password}@{host_port}"))


@pytest.fixture(scope="module")
def pg_encryption_cluster() -> Iterator[tuple[str, str]]:
    env_admin = os.environ.get("PURSUE_TEST_POSTGRES_ADMIN_DSN", "").strip()
    container_name: str | None = None

    if env_admin:
        admin_dsn = env_admin
        _wait_for_postgres(admin_dsn)
    else:
        docker_bin = shutil.which("docker")
        if not docker_bin:
            pytest.fail(
                "Docker CLI is not installed and PURSUE_TEST_POSTGRES_ADMIN_DSN is unset; "
                "real PostgreSQL is required for P2-02 integration tests."
            )
        port = _find_free_port()
        container_name = f"pursue-pg-p202-{uuid.uuid4().hex[:10]}"
        admin_pw = "pursue_admin_p202_pw"
        proc = subprocess.run(
            [
                docker_bin,
                "run",
                "-d",
                "--rm",
                "--name",
                container_name,
                "-e",
                "POSTGRES_USER=pursue_admin",
                "-e",
                f"POSTGRES_PASSWORD={admin_pw}",
                "-e",
                "POSTGRES_DB=pursue_p202_test",
                "-p",
                f"127.0.0.1:{port}:5432",
                "postgres:16-alpine",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            pytest.fail(
                "Unable to start Docker PostgreSQL container for P2-02 tests. "
                f"stderr: {proc.stderr.strip()}"
            )
        admin_dsn = (
            f"postgresql://pursue_admin:{admin_pw}@127.0.0.1:{port}/pursue_p202_test?sslmode=disable"
        )
        try:
            _wait_for_postgres(admin_dsn)
        except Exception:
            subprocess.run([docker_bin, "rm", "-f", container_name], check=False)
            raise

    try:
        downgrade_postgres(admin_dsn, revision="base")
        upgrade_postgres_head(admin_dsn)
        with psycopg.connect(admin_dsn) as conn:
            conn.execute(f"ALTER ROLE pursue_app WITH LOGIN PASSWORD '{APP_ROLE_PASSWORD}';")
            conn.commit()
        app_dsn = _with_app_role_credentials(admin_dsn, "pursue_app", APP_ROLE_PASSWORD)
        yield admin_dsn, app_dsn
    finally:
        if container_name is not None:
            subprocess.run(["docker", "rm", "-f", container_name], check=False)


def _create_tenant_row(boundary: PostgresStorageBoundary, principal: TrustedTenantPrincipal) -> None:
    now = datetime.now(timezone.utc)
    with boundary.tenant_transaction(principal) as conn:
        conn.execute(
            """
            INSERT INTO tenants (id, status, created_at, updated_at)
            VALUES (%s, 'active', %s, %s)
            ON CONFLICT (id) DO NOTHING;
            """,
            (principal.tenant_id, now, now),
        )


# ---------------------------------------------------------------------------
# Unit & KMS adapter tests (real cryptography, no DB required)
# ---------------------------------------------------------------------------


def test_kms_emulator_production_gate_and_cloud_kms_validation() -> None:
    with pytest.raises(ConfigurationError, match="forbidden"):
        LocalKMSEmulator(env="production")

    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            env="production",
            kms_provider="local_emulator",
        )

    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            env="production",
            kms_provider="aws_kms",
        )

    settings = Settings(
        _env_file=None,
        env="test",
        kms_provider="local_emulator",
        kms_key_id="staging-kek",
        kms_emulator_master_secret=SecretStr("deterministic-test-secret-0123"),
    )
    provider = select_kms_provider(settings)
    assert isinstance(provider, LocalKMSEmulator)
    assert provider.provider_name == "local_kms_emulator"

    # AWS KMS missing boto3 fails closed when used
    aws_provider = AWSKMSProvider(
        key_id="arn:aws:kms:us-east-1:123456789012:key/test",
        region_name="us-east-1",
    )
    with pytest.raises(ConfigurationError, match="boto3"):
        aws_provider.wrap_dek(
            plaintext_dek=os.urandom(32),
            encryption_context={"tenant_id": str(uuid.uuid4())},
        )


def test_local_kms_emulator_wrap_unwrap_aad_rotation_and_outage() -> None:
    kms = LocalKMSEmulator(env="test", key_id="pursue-kek")
    dek = os.urandom(32)
    ctx_a = {"tenant_id": str(uuid.uuid4()), "purpose": "candidate_dek", "key_version": "1"}
    ctx_b = {"tenant_id": str(uuid.uuid4()), "purpose": "candidate_dek", "key_version": "1"}

    wrapped = kms.wrap_dek(plaintext_dek=dek, encryption_context=ctx_a)
    assert wrapped.kms_key_version == "v1"
    assert wrapped.wrapped_dek != dek

    unwrapped, kv = kms.unwrap_dek(wrapped_dek=wrapped.wrapped_dek, encryption_context=ctx_a)
    assert unwrapped == dek
    assert kv == "v1"

    # Wrong encryption context rejected
    with pytest.raises(KMSDecryptionError):
        kms.unwrap_dek(wrapped_dek=wrapped.wrapped_dek, encryption_context=ctx_b)

    # KEK rotation keeps prior v1 wrapped DEKs decryptable while new wraps use v2
    new_ver = kms.rotate_kek()
    assert new_ver == "v2"
    still_unwrapped, old_kv = kms.unwrap_dek(wrapped_dek=wrapped.wrapped_dek, encryption_context=ctx_a)
    assert still_unwrapped == dek
    assert old_kv == "v1"

    wrapped_v2 = kms.wrap_dek(plaintext_dek=dek, encryption_context=ctx_a)
    assert wrapped_v2.kms_key_version == "v2"

    # Simulated KMS outage fails closed cleanly
    kms.set_available(False)
    assert kms.health_check() is False
    with pytest.raises(KMSUnavailableError):
        kms.wrap_dek(plaintext_dek=dek, encryption_context=ctx_a)
    with pytest.raises(KMSUnavailableError):
        kms.unwrap_dek(wrapped_dek=wrapped.wrapped_dek, encryption_context=ctx_a)


def test_gcp_cloud_kms_wire_protocol_and_outage_handling() -> None:
    dek = os.urandom(32)
    backing_kms = LocalKMSEmulator(env="test", key_id="gcp-wire-test")
    captured_requests: list[tuple[str, dict]] = []
    key_path = "projects/pursue/locations/us-east1/keyRings/main/cryptoKeys/candidate-kek"

    def _handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer fake-gcp-access-token"
        body = json.loads(request.content.decode("utf-8"))
        captured_requests.append((str(request.url), body))
        if str(request.url).endswith(":encrypt"):
            pt = base64.b64decode(body["plaintext"])
            aad_json = json.loads(base64.b64decode(body["additionalAuthenticatedData"]).decode("utf-8"))
            res = backing_kms.wrap_dek(plaintext_dek=pt, encryption_context=aad_json)
            return httpx.Response(
                200,
                json={
                    "name": f"{key_path}/cryptoKeyVersions/3",
                    "ciphertext": base64.b64encode(res.wrapped_dek).decode("ascii"),
                },
            )
        if str(request.url).endswith(":decrypt"):
            ct = base64.b64decode(body["ciphertext"])
            aad_json = json.loads(base64.b64decode(body["additionalAuthenticatedData"]).decode("utf-8"))
            try:
                pt, _ = backing_kms.unwrap_dek(wrapped_dek=ct, encryption_context=aad_json)
            except KMSDecryptionError:
                return httpx.Response(400, json={"error": {"message": "Decryption failed"}})
            return httpx.Response(
                200,
                json={
                    "plaintext": base64.b64encode(pt).decode("ascii"),
                    "usedPrimary": True,
                },
            )
        return httpx.Response(404)

    gcp = GCPCloudKMSProvider(
        key_name=key_path,
        transport=httpx.MockTransport(_handler),
        token_supplier=lambda: "fake-gcp-access-token",
    )
    ctx = {"tenant_id": str(uuid.uuid4()), "purpose": "candidate_dek", "key_version": "1"}
    wrapped = gcp.wrap_dek(plaintext_dek=dek, encryption_context=ctx)
    assert wrapped.kms_key_version == f"{key_path}/cryptoKeyVersions/3"
    unwrapped, _ = gcp.unwrap_dek(wrapped_dek=wrapped.wrapped_dek, encryption_context=ctx)
    assert unwrapped == dek

    with pytest.raises(KMSDecryptionError):
        gcp.unwrap_dek(
            wrapped_dek=wrapped.wrapped_dek,
            encryption_context={"tenant_id": str(uuid.uuid4()), "purpose": "candidate_dek"},
        )

    outage_gcp = GCPCloudKMSProvider(
        key_name=key_path,
        transport=httpx.MockTransport(lambda req: httpx.Response(503)),
        token_supplier=lambda: "fake-gcp-access-token",
    )
    with pytest.raises(KMSUnavailableError):
        outage_gcp.wrap_dek(plaintext_dek=dek, encryption_context=ctx)


def test_secret_redaction_covers_dek_kek_and_plaintext() -> None:
    log_filter = SensitiveDataFilter()
    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="crypto",
        args=(),
        exc_info=None,
    )
    record.dek = "raw-dek-bytes"
    record.plaintext_dek = "raw-plaintext-dek"
    record.kek = "raw-kek"
    record.master_secret = "super-secret"
    record.kms_emulator_master_secret = "emulator-secret"
    log_filter.filter(record)
    assert record.dek == "[REDACTED]"
    assert record.plaintext_dek == "[REDACTED]"
    assert record.kek == "[REDACTED]"
    assert record.master_secret == "[REDACTED]"
    assert record.kms_emulator_master_secret == "[REDACTED]"


# ---------------------------------------------------------------------------
# Real PostgreSQL + AES-256-GCM integration tests
# ---------------------------------------------------------------------------


@pytest.mark.postgres_integration
def test_envelope_encryption_roundtrip_tamper_aad_and_cross_tenant_substitution(
    pg_encryption_cluster: tuple[str, str],
) -> None:
    admin_dsn, app_dsn = pg_encryption_cluster
    boundary = PostgresStorageBoundary(app_dsn, min_size=1, max_size=4, sslmode="disable")
    boundary.initialize()
    kms = LocalKMSEmulator(env="test", key_id="pursue-kek-test")
    key_manager = TenantKeyManager(storage=boundary, kms_provider=kms)
    cipher = EnvelopeEncryptionService(key_manager)

    try:
        tenant_a = uuid.uuid4()
        tenant_b = uuid.uuid4()
        principal_a = TrustedTenantPrincipal.from_trusted_uuid(tenant_a, actor_id="a")
        principal_b = TrustedTenantPrincipal.from_trusted_uuid(tenant_b, actor_id="b")
        _create_tenant_row(boundary, principal_a)
        _create_tenant_row(boundary, principal_b)

        meta_a = key_manager.provision_initial_key(principal_a)
        key_manager.provision_initial_key(principal_b)
        assert meta_a.key_version == 1
        assert meta_a.dek_algorithm == "AES-256-GCM"

        profile_id_a = uuid.uuid4()
        secret_profile = {
            "identity": {"headline": "Senior Distributed Systems Engineer — Confidential"},
            "skills": ["Python", "PostgreSQL", "Cryptography"],
        }
        env_bytes_1, env_meta = cipher.encrypt_json(
            principal_a,
            table_name="candidate_profiles",
            record_id=profile_id_a,
            purpose="profile_payload",
            payload=secret_profile,
        )
        env_bytes_2, _ = cipher.encrypt_json(
            principal_a,
            table_name="candidate_profiles",
            record_id=profile_id_a,
            purpose="profile_payload",
            payload=secret_profile,
        )
        assert env_meta.algorithm == "AES-256-GCM"
        assert env_meta.payload_version == 1
        # Fresh random 96-bit nonces produce distinct ciphertexts for identical plaintexts
        assert env_bytes_1 != env_bytes_2
        assert b"Confidential" not in env_bytes_1

        # Store ciphertext into PostgreSQL BYTEA with NULL plaintext profile_json
        now = datetime.now(timezone.utc)
        with boundary.tenant_transaction(principal_a) as conn:
            conn.execute(
                """
                INSERT INTO candidate_profiles (
                    id, tenant_id, current_version, profile_json,
                    encrypted_payload, encryption_key_version, created_at, updated_at
                )
                VALUES (%s, %s, 1, NULL, %s, %s, %s, %s);
                """,
                (profile_id_a, tenant_a, env_bytes_1, env_meta.key_version, now, now),
            )

        # Verify database admin sees ONLY ciphertext and wrapped DEK (never plaintext or raw DEK)
        with psycopg.connect(admin_dsn) as conn:
            stored = conn.execute(
                "SELECT profile_json, encrypted_payload FROM candidate_profiles WHERE id = %s;",
                (profile_id_a,),
            ).fetchone()
            assert stored[0] is None
            assert b"Confidential" not in bytes(stored[1])

            key_row = conn.execute(
                "SELECT wrapped_dek, dek_algorithm FROM tenant_encryption_keys WHERE tenant_id = %s;",
                (tenant_a,),
            ).fetchone()
            assert key_row[1] == "AES-256-GCM"
            assert len(bytes(key_row[0])) >= 16

        # Decryption roundtrip succeeds
        with boundary.tenant_transaction(principal_a) as conn:
            row = conn.execute(
                "SELECT encrypted_payload FROM candidate_profiles WHERE id = %s;",
                (profile_id_a,),
            ).fetchone()
            decrypted, parsed_meta = cipher.decrypt_json(
                principal_a,
                table_name="candidate_profiles",
                record_id=profile_id_a,
                purpose="profile_payload",
                envelope_bytes=bytes(row["encrypted_payload"]),
                conn=conn,
            )
            assert decrypted == secret_profile
            assert parsed_meta.dek_id == meta_a.dek_id

        # Tampered ciphertext rejected
        parsed = json.loads(env_bytes_1.decode("utf-8"))
        ct_raw = bytearray(base64.urlsafe_b64decode(parsed["ct"]))
        ct_raw[0] ^= 0xFF
        tampered_ct = dict(parsed, ct=base64.urlsafe_b64encode(bytes(ct_raw)).decode("ascii"))
        with pytest.raises(PayloadDecryptionError):
            cipher.decrypt_json(
                principal_a,
                table_name="candidate_profiles",
                record_id=profile_id_a,
                purpose="profile_payload",
                envelope_bytes=json.dumps(tampered_ct).encode("utf-8"),
            )

        # Tampered nonce rejected
        iv_raw = bytearray(base64.urlsafe_b64decode(parsed["iv"]))
        iv_raw[0] ^= 0x01
        tampered_iv = dict(parsed, iv=base64.urlsafe_b64encode(bytes(iv_raw)).decode("ascii"))
        with pytest.raises(PayloadDecryptionError):
            cipher.decrypt_json(
                principal_a,
                table_name="candidate_profiles",
                record_id=profile_id_a,
                purpose="profile_payload",
                envelope_bytes=json.dumps(tampered_iv).encode("utf-8"),
            )

        # Tampered GCM tag (last 16 bytes) rejected
        tag_raw = bytearray(base64.urlsafe_b64decode(parsed["ct"]))
        tag_raw[-1] ^= 0x80
        tampered_tag = dict(parsed, ct=base64.urlsafe_b64encode(bytes(tag_raw)).decode("ascii"))
        with pytest.raises(PayloadDecryptionError):
            cipher.decrypt_json(
                principal_a,
                table_name="candidate_profiles",
                record_id=profile_id_a,
                purpose="profile_payload",
                envelope_bytes=json.dumps(tampered_tag).encode("utf-8"),
            )

        # Cross-record substitution (same tenant, different record_id) rejected
        with pytest.raises(PayloadDecryptionError):
            cipher.decrypt_json(
                principal_a,
                table_name="candidate_profiles",
                record_id=uuid.uuid4(),
                purpose="profile_payload",
                envelope_bytes=env_bytes_1,
            )

        # Wrong AAD table/purpose rejected
        with pytest.raises(PayloadDecryptionError):
            cipher.decrypt_json(
                principal_a,
                table_name="evidence_records",
                record_id=profile_id_a,
                purpose="profile_payload",
                envelope_bytes=env_bytes_1,
            )
        with pytest.raises(PayloadDecryptionError):
            cipher.decrypt_json(
                principal_a,
                table_name="candidate_profiles",
                record_id=profile_id_a,
                purpose="cover_letter_text",
                envelope_bytes=env_bytes_1,
            )

        # Cross-tenant ciphertext substitution rejected
        with pytest.raises(PayloadDecryptionError):
            cipher.decrypt_json(
                principal_b,
                table_name="candidate_profiles",
                record_id=profile_id_a,
                purpose="profile_payload",
                envelope_bytes=env_bytes_1,
            )

        # Tenant B cannot see Tenant A's wrapped keys via Postgres RLS
        with boundary.tenant_transaction(principal_b) as conn:
            keys_seen_by_b = conn.execute(
                "SELECT id FROM tenant_encryption_keys WHERE tenant_id = %s;",
                (tenant_a,),
            ).fetchall()
            assert keys_seen_by_b == []
    finally:
        boundary.close()


@pytest.mark.postgres_integration
def test_key_lifecycle_rotation_reencryption_revocation_and_no_silent_regen(
    pg_encryption_cluster: tuple[str, str],
) -> None:
    admin_dsn, app_dsn = pg_encryption_cluster
    boundary = PostgresStorageBoundary(app_dsn, min_size=1, max_size=4, sslmode="disable")
    boundary.initialize()
    kms = LocalKMSEmulator(env="test", key_id="pursue-kek-lifecycle")
    manager_1 = TenantKeyManager(storage=boundary, kms_provider=kms, cache_ttl_seconds=300)
    # Second manager simulates another serverless function instance with separate RAM cache
    manager_2 = TenantKeyManager(storage=boundary, kms_provider=kms, cache_ttl_seconds=300)
    cipher_1 = EnvelopeEncryptionService(manager_1)
    cipher_2 = EnvelopeEncryptionService(manager_2)

    try:
        # Missing key fails closed; never silently creates a key
        tenant_missing = uuid.uuid4()
        principal_missing = TrustedTenantPrincipal.from_trusted_uuid(tenant_missing)
        _create_tenant_row(boundary, principal_missing)
        with pytest.raises(EncryptionKeyMissingError):
            manager_1.get_active_dek(principal_missing)
        with pytest.raises(EncryptionKeyMissingError):
            cipher_1.encrypt_text(
                principal_missing,
                table_name="candidate_profiles",
                record_id="rec-1",
                purpose="profile_payload",
                plaintext="secret",
            )

        # Initial provision works once; duplicate provision fails closed
        tenant_id = uuid.uuid4()
        principal = TrustedTenantPrincipal.from_trusted_uuid(tenant_id)
        _create_tenant_row(boundary, principal)
        meta_v1 = manager_1.provision_initial_key(principal)
        assert meta_v1.key_version == 1
        with pytest.raises(EncryptionKeyAlreadyExistsError):
            manager_1.provision_initial_key(principal)

        ct_v1, env_v1 = cipher_1.encrypt_text(
            principal,
            table_name="candidate_profiles",
            record_id="rec-rot",
            purpose="profile_payload",
            plaintext="v1 confidential resume",
        )
        assert env_v1.key_version == 1

        # Rotate v1 -> v2
        meta_v2 = manager_1.rotate_tenant_key(principal)
        assert meta_v2.key_version == 2
        assert manager_1.cache.size() == 0

        # New encryption uses v2; legacy v1 ciphertext still decrypts via retired_decrypt_only key
        ct_v2, env_v2 = cipher_1.encrypt_text(
            principal,
            table_name="candidate_profiles",
            record_id="rec-rot-2",
            purpose="profile_payload",
            plaintext="v2 confidential resume",
        )
        assert env_v2.key_version == 2
        assert cipher_1.decrypt_text(
            principal,
            table_name="candidate_profiles",
            record_id="rec-rot",
            purpose="profile_payload",
            envelope_bytes=ct_v1,
        )[0] == "v1 confidential resume"

        # Re-encrypt v1 ciphertext onto active key v2
        reencrypted_ct, re_meta = cipher_1.reencrypt_bytes(
            principal,
            table_name="candidate_profiles",
            record_id="rec-rot",
            purpose="profile_payload",
            envelope_bytes=ct_v1,
        )
        assert re_meta.key_version == 2
        assert cipher_2.decrypt_bytes(
            principal,
            table_name="candidate_profiles",
            record_id="rec-rot",
            purpose="profile_payload",
            envelope_bytes=reencrypted_ct,
        )[0] == b"v1 confidential resume"

        # Warm manager_1 cache with v2, then KMS goes down -> cached v2 still serves decrypt cleanly,
        # while a cold manager_uncached fails closed with KMSUnavailableError (no plaintext fallback!)
        assert cipher_1.decrypt_text(
            principal,
            table_name="candidate_profiles",
            record_id="rec-rot-2",
            purpose="profile_payload",
            envelope_bytes=ct_v2,
        )[0] == "v2 confidential resume"

        cold_manager = TenantKeyManager(storage=boundary, kms_provider=kms, cache_ttl_seconds=0)
        cold_cipher = EnvelopeEncryptionService(cold_manager)
        kms.set_available(False)
        with pytest.raises(KMSUnavailableError):
            cold_cipher.decrypt_text(
                principal,
                table_name="candidate_profiles",
                record_id="rec-rot-2",
                purpose="profile_payload",
                envelope_bytes=ct_v2,
            )
        kms.set_available(True)

        # Cross-instance revocation: manager_2 revokes & crypto-shreds; manager_1 cache must NOT bypass revocation!
        revoked_count = manager_2.revoke_tenant_keys(principal, destroy_wrapped_material=True)
        assert revoked_count == 2
        assert manager_2.cache.size() == 0

        # manager_1 STILL had v2 in its RAM cache, but DB status='revoked' blocks it immediately!
        with pytest.raises(EncryptionKeyRevokedError):
            cipher_1.decrypt_text(
                principal,
                table_name="candidate_profiles",
                record_id="rec-rot-2",
                purpose="profile_payload",
                envelope_bytes=ct_v2,
            )
        assert manager_1.cache.size() == 0

        # Trying to re-provision after revocation fails closed (never regenerates!)
        with pytest.raises(EncryptionKeyRevokedError):
            manager_1.provision_initial_key(principal)
        with pytest.raises(EncryptionKeyRevokedError):
            manager_1.rotate_tenant_key(principal)

        # Verify wrapped_dek material is destroyed in DB
        with psycopg.connect(admin_dsn) as conn:
            wrapped_rows = conn.execute(
                "SELECT status, wrapped_dek FROM tenant_encryption_keys WHERE tenant_id = %s;",
                (tenant_id,),
            ).fetchall()
            assert all(r[0] == "revoked" and r[1] is None for r in wrapped_rows)
    finally:
        boundary.close()


@pytest.mark.postgres_integration
def test_corrupted_wrapped_dek_fails_closed_without_regeneration(
    pg_encryption_cluster: tuple[str, str],
) -> None:
    admin_dsn, app_dsn = pg_encryption_cluster
    boundary = PostgresStorageBoundary(app_dsn, min_size=1, max_size=2, sslmode="disable")
    boundary.initialize()
    kms = LocalKMSEmulator(env="test", key_id="pursue-kek-corrupt")
    manager = TenantKeyManager(storage=boundary, kms_provider=kms, cache_ttl_seconds=0)

    try:
        tenant_id = uuid.uuid4()
        principal = TrustedTenantPrincipal.from_trusted_uuid(tenant_id)
        _create_tenant_row(boundary, principal)
        manager.provision_initial_key(principal)

        # Corrupt wrapped DEK ciphertext in PostgreSQL
        with psycopg.connect(admin_dsn) as conn:
            conn.execute(
                "UPDATE tenant_encryption_keys SET wrapped_dek = %s WHERE tenant_id = %s;",
                (b"corrupted-wrapped-dek-payload-012345", tenant_id),
            )
            conn.commit()

        with pytest.raises(EncryptionKeyCorruptedError):
            manager.get_active_dek(principal)

        # Must NOT have regenerated a replacement key
        with psycopg.connect(admin_dsn) as conn:
            count = conn.execute(
                "SELECT count(*) FROM tenant_encryption_keys WHERE tenant_id = %s;",
                (tenant_id,),
            ).fetchone()[0]
            assert count == 1
    finally:
        boundary.close()


def test_dek_cache_ttl_expiration_and_eviction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import pursue_api.persistence.encryption as enc_mod

    now = [1000.0]
    monkeypatch.setattr(enc_mod.time, "monotonic", lambda: now[0])

    cache = DEKCache(ttl_seconds=60, max_entries=2)
    t1, t2, t3 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    d1, d2, d3 = os.urandom(32), os.urandom(32), os.urandom(32)
    cache.put(tenant_id=t1, key_version=1, dek=d1, dek_id=uuid.uuid4(), kms_key_version="v1")
    cache.put(tenant_id=t2, key_version=1, dek=d2, dek_id=uuid.uuid4(), kms_key_version="v1")
    assert cache.size() == 2

    # Adding 3rd entry evicts least recently used (t1)
    cache.put(tenant_id=t3, key_version=1, dek=d3, dek_id=uuid.uuid4(), kms_key_version="v1")
    assert cache.get(t1, 1) is None
    assert cache.get(t2, 1) is not None
    assert cache.get(t3, 1) is not None

    # Advancing monotonic clock past TTL expires t2 and zeroizes its entry
    now[0] = 1061.0
    assert cache.get(t2, 1) is None
    assert cache.get(t3, 1) is None

    cache.put(tenant_id=t2, key_version=1, dek=d2, dek_id=uuid.uuid4(), kms_key_version="v1")
    cache.invalidate_tenant(t2)
    assert cache.get(t2, 1) is None
    cache.clear()
    assert cache.size() == 0
