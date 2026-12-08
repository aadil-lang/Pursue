"""Hosted PostgreSQL repositories enforcing RLS and AES-256-GCM envelope encryption."""

from pursue_api.persistence.postgres_repos.application_repository import (
    PostgresApplicationRepository,
)
from pursue_api.persistence.postgres_repos.candidate_repository import (
    PostgresCandidateRepository,
)
from pursue_api.persistence.postgres_repos.consent_repository import (
    PostgresConsentRepository,
)
from pursue_api.persistence.postgres_repos.decision_repository import (
    PostgresDecisionRepository,
)
from pursue_api.persistence.postgres_repos.discovery_repository import (
    PostgresDiscoveryRepository,
)
from pursue_api.persistence.postgres_repos.document_repository import (
    PostgresDocumentRepository,
)
from pursue_api.persistence.postgres_repos.employer_repository import (
    PostgresEmployerRepository,
)
from pursue_api.persistence.postgres_repos.interview_repository import (
    PostgresInterviewRepository,
)
from pursue_api.persistence.postgres_repos.relevance_repository import (
    PostgresRelevanceRepository,
)
from pursue_api.persistence.postgres_repos.workflow_repository import (
    PostgresWorkflowRepository,
)

__all__ = [
    "PostgresApplicationRepository",
    "PostgresCandidateRepository",
    "PostgresConsentRepository",
    "PostgresDecisionRepository",
    "PostgresDiscoveryRepository",
    "PostgresDocumentRepository",
    "PostgresEmployerRepository",
    "PostgresInterviewRepository",
    "PostgresRelevanceRepository",
    "PostgresWorkflowRepository",
]
