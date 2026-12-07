# Tests

This folder contains unit and local integration tests for data validation, ingestion, calculations, analytics, security configuration, and replay behavior.

## Coverage

- Parsing, event validation, source timezone handling, and station references.
- Compose MQTT loopback/remote binding, host-port override, and broker TLS, authentication, and ACL configuration.
- Offline loading, duplicate event handling, conflict audit, and rejected-payload quarantine.
- Stage 1/Stage 2 source routing, immutable offline records, and live-query exclusion of archived MQTT rows.
- Fare rounding, e-bike energy, missing coordinates, time-range boundaries, and trend aggregation.
- Analytics API authentication and bad-range handling; TLS connection configuration and migration idempotency.
- Latest station snapshot ordering, warning retention, missing reports/coordinates, and API authentication/query validation.
- Stage 1 completion-marker invalidation after changed/added station references, safe no-op reference upserts, and subprocess crash/retry recovery across a committed loader batch.
- Stage 2 active-trip snapshots, including matched starts/ends, historical Stage 1 starts, and rejected end events.
- MQTT topic routing, batch pacing (10 events every 2 s with a fake clock), single-instance lock, batch-boundary checkpoint resume, failed publish handling, and online views reflecting only persisted events.
- Station/day feature windows, trip de-duplication, missing energy/occupancy, clustering model persistence/prediction, explainable flags, and authenticated ML API range/evolution behavior.
- The dataset-backed SQLite loader integration test (discovered by `unittest`).

The tests do not replace the Docker integration checks for real MySQL TLS, broker TLS, or Node-RED. Those services must be started separately for end-to-end verification.

## Compose end-to-end verification

For isolated Compose runs, use [`compose-e2e.override.yml`](compose-e2e.override.yml) to bind MQTT and dashboard to loopback on alternate ports. Choose a unique Compose project name so its named volumes do not overlap the normal project. Follow the setup, import, replay, recovery, and cleanup commands in the [dated E2E verification record](compose-e2e-verification-2026-12-04.md). The record distinguishes checks that passed from checks not performed.

## Run

From the repository root:

```powershell
python -m pip install -r processor\requirements.txt
python -m pip install -r ml_processor\requirements.txt
python -m unittest discover -s tests -v
```

Run an individual module with, for example, `python -m unittest tests.test_replay -v`. See the root [README](../README.md) for Compose checks.
Run the focused loader recovery checks with `python -m unittest tests.test_stage1_import tests.test_loader_local -v`; both are discovered by the repository's `unittest` runner.

The dashboard's pure date parser/formatter checks use Node.js and its pinned Leaflet install:

```powershell
npm --prefix dashboard ci
npm --prefix dashboard test
```
