# Audit remediation plan: verify Compose and end-to-end operation

## Problem

Compose configuration parsing passed during the audit, but the Docker daemon was unavailable. The five-service runtime, real TLS connections, database persistence, publisher replay, dashboard rendering, and restart behavior therefore remain unverified.

## Scope

Execute and record an end-to-end verification on a Docker-enabled environment using the supplied dataset and existing service architecture. Fix only defects discovered that block the documented setup and required behavior; do not replace the architecture or claim success without observed evidence.

## Verification tasks

1. Start from the documented setup on a clean checkout and build/start the five cloud services. Confirm health checks, dependencies, logs, restart policy, and named volumes.
2. Verify secure connections: MQTT TLS with certificate validation, MySQL TLS, and authenticated dashboard-to-processor HTTPS. Confirm invalid certificates/plaintext are rejected where applicable.
3. Bulk-load Stage 1 and verify the actual station/event/warning counts, idempotent reimport, and readiness of the ML training gate.
4. Start the publisher and replay the supplied Stage 2 file using the configured topic prefix and replay speed. Verify acknowledgements, processor persistence, and correct routing into the Stage 2 stream.
5. Verify the dashboard renders database-backed historical and online metrics, active trips, station status, and model outputs with configurable date ranges and correct empty/unknown states.
6. Exercise a controlled service restart and graceful shutdown; verify persisted data, replay/checkpoint behavior, and recovery.
7. Record commands, measured results, and environment limitations. File follow-up implementation work for reproducible defects; never describe unavailable checks as passed.

## Likely files

- `docker-compose.yml`
- `README.md` and service-specific READMEs
- Existing processor, publisher, database, ML, and dashboard configuration
- Existing tests and any focused integration test harness

## Acceptance criteria

- All five cloud services reach healthy state and recover according to configured restart behavior.
- TLS/authentication checks succeed against actual running services; verification is not disabled.
- Stage 1 import, Stage 2 replay, persistence, dashboard visibility, and restart behavior are observed end to end.
- Counts and stream boundaries agree with the supplied dataset; no synthetic messages are used.
- Results clearly separate passed, failed, and not-run checks, including Docker or certificate prerequisites.

## Boundaries

Use an isolated Compose project and disposable test volumes where possible. Do not reset or delete existing repository/runtime volumes. A successful `docker compose config` is not evidence that images build or services work.
