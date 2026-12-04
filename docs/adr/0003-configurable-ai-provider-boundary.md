# ADR 0003: Configurable AI Provider Abstraction

- **Status:** Accepted
- **Date:** 2026-12-04

## Context
Future phases will integrate Gemini for candidate intelligence workflows, while Phase 1, Task 1 forbids introducing live Gemini calls or unnecessary dependencies.

## Decision
Define `AIProvider` and `create_ai_provider(settings)` in `pursue_api.integrations.ai.base`, defaulting `PURSUE_AI_PROVIDER` to `"none"`. Provide `GeminiProviderAdapter` as an inactive configuration stub (`active=False`, raises `IntegrationNotConfiguredError` if invoked) without importing a Gemini SDK or making network calls.

## Consequences
- No AI SDK bloat or unintended external network traffic in Phase 1, Task 1.
- Clean injection point for future Gemini integration and mocking in tests.
