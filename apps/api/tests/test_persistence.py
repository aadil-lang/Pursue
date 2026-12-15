"""Tests for SQLCipher encrypted persistence and OS credential key management."""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path

import pytest
from keyring.backends import fail, null
from keyring.errors import KeyringError

from pursue_api.core.config import Settings
from pursue_api.core.exceptions import (
    ConfigurationError,
    CredentialStoreError,
    DatabaseDecryptionError,
    MissingEncryptionKeyError,
    PersistenceError,
)
from pursue_api.persistence.database import UnencryptedStorageKeyProvider
from pursue_api.persistence.keys import (
    InMemoryTestKeyProvider,
    OSKeyringStorageKeyProvider,
    select_key_provider,
)
from pursue_api.persistence.sqlite import SQLiteStorageBoundary


class _MockKeyringBackend:
    """In-memory mock mimicking an OS credential store."""

    def __init__(self) -> None:
        self.store: dict[tuple[str, str], str] = {}
        self.set_calls = 0

    def get_password(self, service: str, username: str) -> str | None:
        return self.store.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.set_calls += 1
        self.store[(service, username)] = password


class _BrokenKeyringBackend:
    """Mock keyring backend raising KeyringError on read/write."""

    def get_password(self, service: str, username: str) -> str | None:
        raise KeyringError("Credential store locked")

    def set_password(self, service: str, username: str, password: str) -> None:
        raise KeyringError("Credential store locked")


def test_new_encrypted_database_creation_and_reopen_with_same_key(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    db_file = tmp_path / "nested" / "pursue.db"
    mock_keyring = _MockKeyringBackend()
    provider_1 = OSKeyringStorageKeyProvider(
        db_path=str(db_file), keyring_backend=mock_keyring
    )

    with caplog.at_level(logging.INFO, logger="pursue_api"):
        storage_1 = SQLiteStorageBoundary(str(db_file), key_provider=provider_1)
        storage_1.initialize()
        health_1 = storage_1.check_health()
        assert storage_1.cipher_version
        storage_1.close()

    assert db_file.exists()
    assert health_1.status == "ok"
    assert health_1.backend == "sqlite"
    assert health_1.encrypted is True
    assert mock_keyring.set_calls == 1

    # Key must never appear in logs.
    stored_key = provider_1.get_existing_key()
    assert stored_key is not None and len(stored_key) == 64
    for record in caplog.records:
        assert stored_key not in f"{record.getMessage()} {vars(record)}"

    # Reopen with a fresh provider instance backed by the same credential store.
    provider_2 = OSKeyringStorageKeyProvider(
        db_path=str(db_file), keyring_backend=mock_keyring
    )
    storage_2 = SQLiteStorageBoundary(str(db_file), key_provider=provider_2)
    storage_2.initialize()
    health_2 = storage_2.check_health()
    assert health_2.status == "ok"
    assert health_2.encrypted is True
    assert mock_keyring.set_calls == 1  # Never overwritten on reopen.

    # Verify schema_migrations table exists inside the encrypted DB.
    assert storage_2._connection is not None
    rows = storage_2._connection.execute(
        "SELECT version, name FROM schema_migrations;"
    ).fetchall()
    assert [(int(r[0]), str(r[1])) for r in rows] == [
        (1, "0001_initial_schema_migrations"),
        (2, "0002_candidate_intelligence_model"),
        (3, "0003_job_discovery_foundation"),
        (4, "0004_relevance_engine"),
        (5, "0005_employer_intelligence"),
        (6, "0006_opportunity_decisions"),
        (7, "0007_application_preparation"),
        (8, "0008_interview_preparation"),
        (9, "0009_private_object_storage"),
        (10, "0010_durable_consent"),
        (11, "0011_durable_workflows"),
        (12, "0012_security_ops_hardening"),
        (13, "0013_aws_free_storage_provider"),
    ]
    storage_2.close()


def test_encrypted_database_cannot_be_opened_as_plaintext_sqlite(tmp_path: Path) -> None:
    db_file = tmp_path / "encrypted.db"
    key_provider = InMemoryTestKeyProvider(env="test")
    storage = SQLiteStorageBoundary(str(db_file), key_provider=key_provider)
    storage.initialize()
    storage.close()

    header = db_file.read_bytes()[:16]
    assert header != b"SQLite format 3\x00"

    plain_conn = sqlite3.connect(str(db_file))
    try:
        with pytest.raises(sqlite3.DatabaseError):
            plain_conn.execute("SELECT count(*) FROM sqlite_master;").fetchall()
    finally:
        plain_conn.close()


def test_reopening_with_wrong_key_fails_safely(tmp_path: Path) -> None:
    db_file = tmp_path / "encrypted.db"
    correct_provider = InMemoryTestKeyProvider(env="test")
    storage_1 = SQLiteStorageBoundary(str(db_file), key_provider=correct_provider)
    storage_1.initialize()
    storage_1.close()

    wrong_provider = InMemoryTestKeyProvider(env="test", initial_key="0" * 64)
    storage_2 = SQLiteStorageBoundary(str(db_file), key_provider=wrong_provider)
    with pytest.raises(DatabaseDecryptionError):
        storage_2.initialize()

    assert storage_2.check_health().status == "error"
    assert storage_2.check_health().encrypted is False


def test_missing_key_for_existing_database_fails_without_overwriting(
    tmp_path: Path,
) -> None:
    db_file = tmp_path / "existing.db"
    first_provider = InMemoryTestKeyProvider(env="test")
    storage_1 = SQLiteStorageBoundary(str(db_file), key_provider=first_provider)
    storage_1.initialize()
    storage_1.close()

    empty_keyring = _MockKeyringBackend()
    missing_key_provider = OSKeyringStorageKeyProvider(
        db_path=str(db_file), keyring_backend=empty_keyring
    )
    storage_2 = SQLiteStorageBoundary(str(db_file), key_provider=missing_key_provider)

    with pytest.raises(MissingEncryptionKeyError):
        storage_2.initialize()

    assert empty_keyring.set_calls == 0


def test_corrupted_database_file_fails_safely(tmp_path: Path) -> None:
    db_file = tmp_path / "corrupt.db"
    db_file.write_bytes(b"corrupted-not-a-valid-sqlcipher-database" * 100)

    provider = InMemoryTestKeyProvider(env="test", initial_key="a" * 64)
    storage = SQLiteStorageBoundary(str(db_file), key_provider=provider)
    with pytest.raises(DatabaseDecryptionError):
        storage.initialize()


def test_unavailable_or_broken_credential_store_fails_safely(tmp_path: Path) -> None:
    db_file = tmp_path / "pursue.db"

    for unavailable in (fail.Keyring(), null.Keyring()):
        provider = OSKeyringStorageKeyProvider(
            db_path=str(db_file), keyring_backend=unavailable
        )
        with pytest.raises(CredentialStoreError):
            provider.get_existing_key()

    broken_provider = OSKeyringStorageKeyProvider(
        db_path=str(db_file), keyring_backend=_BrokenKeyringBackend()
    )
    with pytest.raises(CredentialStoreError):
        broken_provider.get_existing_key()
    with pytest.raises(CredentialStoreError):
        broken_provider.create_and_store_key()


def test_unencrypted_fallback_is_rejected(tmp_path: Path) -> None:
    db_file = tmp_path / "plain.db"
    with pytest.raises(PersistenceError):
        SQLiteStorageBoundary(
            str(db_file), key_provider=UnencryptedStorageKeyProvider()
        )


def test_in_memory_test_key_provider_blocked_outside_test_env() -> None:
    with pytest.raises(ConfigurationError):
        InMemoryTestKeyProvider(env="production")

    with pytest.raises(ConfigurationError):
        InMemoryTestKeyProvider(env="development")

    prod_settings = Settings(_env_file=None, env="production")
    selected = select_key_provider(prod_settings)
    assert isinstance(selected, OSKeyringStorageKeyProvider)


def test_sqlite_boundary_supports_in_memory_encrypted_database() -> None:
    storage = SQLiteStorageBoundary(
        ":memory:", key_provider=InMemoryTestKeyProvider(env="test")
    )
    storage.initialize()
    health = storage.check_health()
    assert health.status == "ok"
    assert health.backend == "sqlite"
    assert health.encrypted is True
    storage.close()


def test_concurrent_transactions_reads_rollback_nested_and_scheduler_interop(
    tmp_path: Path,
) -> None:
    import asyncio
    from concurrent.futures import ThreadPoolExecutor

    from pursue_api.domain.candidate import CandidateProfileData, ProfessionalIdentity
    from pursue_api.domain.candidate import CandidateProfileService
    from pursue_api.domain.discovery import CrawlRunRecord, RegisteredSource
    from pursue_api.persistence.candidate_repository import SQLCipherCandidateRepository
    from pursue_api.persistence.discovery_repository import SQLCipherDiscoveryRepository

    db_file = tmp_path / "concurrent.db"
    storage = SQLiteStorageBoundary(
        str(db_file), key_provider=InMemoryTestKeyProvider(env="test")
    )
    storage.initialize()

    with storage.transaction() as conn:
        conn.execute("CREATE TABLE concurrency_counter (id INTEGER PRIMARY KEY, val INTEGER NOT NULL);")
        conn.execute("INSERT INTO concurrency_counter (id, val) VALUES (1, 0);")

    # 1. Nested transactions in the same thread must fail explicitly without committing outer work.
    with pytest.raises(PersistenceError):
        with storage.transaction() as outer_conn:
            outer_conn.execute("UPDATE concurrency_counter SET val = 999 WHERE id = 1;")
            with storage.transaction():
                pass
    val_after_nested = storage.get_connection().execute(
        "SELECT val FROM concurrency_counter WHERE id = 1;"
    ).fetchone()[0]
    assert val_after_nested == 0

    # 2. Concurrent writers + readers + isolated rollbacks across worker threads.
    def _writer_increment(idx: int) -> None:
        if idx % 5 == 0:
            try:
                with storage.transaction() as conn:
                    cur = int(conn.execute("SELECT val FROM concurrency_counter WHERE id = 1;").fetchone()[0])
                    conn.execute("UPDATE concurrency_counter SET val = ? WHERE id = 1;", (cur + 100,))
                    raise RuntimeError("Simulated rollback")
            except RuntimeError:
                return
        with storage.transaction() as conn:
            cur = int(conn.execute("SELECT val FROM concurrency_counter WHERE id = 1;").fetchone()[0])
            conn.execute("UPDATE concurrency_counter SET val = ? WHERE id = 1;", (cur + 1,))

    def _reader_check() -> int:
        with storage.read_connection() as conn:
            return int(conn.execute("SELECT val FROM concurrency_counter WHERE id = 1;").fetchone()[0])

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = []
        for i in range(40):
            futures.append(pool.submit(_writer_increment, i))
            futures.append(pool.submit(_reader_check))
        for fut in futures:
            res = fut.result()
            if isinstance(res, int):
                # Rolled-back +100 spike must NEVER become visible to readers.
                assert res < 100

    # 32 committed increments (40 total minus 8 multiples of 5) with zero lost updates.
    final_val = storage.get_connection().execute(
        "SELECT val FROM concurrency_counter WHERE id = 1;"
    ).fetchone()[0]
    assert final_val == 32

    # 3. Scheduler-style async DB access concurrent with API-style threadpool access.
    disc_repo = SQLCipherDiscoveryRepository(storage)
    cand_svc = CandidateProfileService(SQLCipherCandidateRepository(storage))
    now_iso = "2026-12-04T00:00:00Z"
    disc_repo.create_source(
        RegisteredSource(
            source_id="src-conc",
            owner_id="local-default",
            adapter_type="greenhouse",
            employer_name="ConcCo",
            board_identifier="concco",
            career_page_url=None,
            poll_interval_seconds=3600,
            enabled=True,
            health_status="healthy",
            consecutive_failures=0,
            last_run_at=None,
            last_success_at=None,
            last_error_code=None,
            last_error_message=None,
            page_structure_fingerprint=None,
            created_at=now_iso,
            updated_at=now_iso,
        )
    )

    async def _run_concurrent_async_and_threads() -> None:
        async def _sched_writes() -> None:
            for idx in range(5):
                run = CrawlRunRecord(
                    run_id=f"run-conc-{idx}",
                    source_id="src-conc",
                    owner_id="local-default",
                    trigger_type="scheduled",
                    status="running",
                    started_at=now_iso,
                    finished_at=None,
                    jobs_seen=0,
                    jobs_new=0,
                    jobs_updated=0,
                    jobs_reposted=0,
                    jobs_expired=0,
                    duplicates_detected=0,
                    warnings=[],
                    error_code=None,
                    error_message=None,
                )
                disc_repo.create_crawl_run(run)
                await asyncio.sleep(0.005)

        def _api_thread_writes() -> int:
            created = 0
            for idx in range(5):
                cand_svc.create_profile(
                    owner_id="local-default",
                    profile_data=CandidateProfileData(
                        identity=ProfessionalIdentity(headline=f"Role {idx}")
                    ),
                )
                created += 1
            return created

        res = await asyncio.gather(_sched_writes(), asyncio.to_thread(_api_thread_writes))
        assert res[1] == 5

    asyncio.run(_run_concurrent_async_and_threads())
    assert len(cand_svc.list_profiles(owner_id="local-default")) == 5
    assert len(disc_repo.list_crawl_runs(source_id="src-conc", owner_id="local-default")) == 5
    storage.close()
