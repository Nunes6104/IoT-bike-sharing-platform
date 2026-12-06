# Audit remediation plan: prevent ML training on partial Stage 1 data

## Problem

The ML service can start training while the offline Stage 1 import is still running. A model trained from a partial prefix can be persisted and reused, leaving the station-profile baseline incomplete.

## Scope

Add a reliable completion gate for initial Stage 1 model training and ensure that persisted Stage 1 profiles can be rebuilt from the complete source. Preserve existing Stage 1/Stage 2 stream separation. Do not change the required feature set or introduce synthetic data.

## Implementation tasks

1. Inspect the offline loader, service lifecycle, model refresh logic, and existing persistence schema to identify a trustworthy way to represent completion of the expected Stage 1 import.
2. Record and validate completion evidence, such as the expected dataset identity and sequence coverage or an explicit successful loader marker. Do not treat container health or an arbitrary minimum row count as proof of completion.
3. Prevent training and baseline profile writes until completion is verified. Make the behavior explicit in logs and service readiness/status.
4. Ensure a model refresh can replace or rebuild stale Stage 1 assignments rather than preserving partial rows.
5. Add tests for partial import, completed import, import interruption/restart, and refresh after completion.

## Likely files

- `ml_processor/profiles.py` and ML service startup/runtime code
- `processor/offline_loader.py` and the loader-to-ML completion interface
- `database/migrations/` only if a durable completion marker requires a schema change
- `docker-compose.yml` only if service coordination must change
- `tests/test_ml_processor.py`, loader tests, and persistence tests

## Acceptance criteria

- A partial Stage 1 dataset cannot create or activate a model or baseline profiles.
- Training begins only after the configured complete Stage 1 import has been verified.
- The trained model and assignments correspond to the complete Stage 1 stream and are safely refreshable.
- Service interruption and restart cannot bypass the gate or make partial profiles appear complete.
- Focused ML, loader, and persistence tests pass; the full relevant suite is run and results are reported accurately.

## Boundaries

This plan does not implement new ML features or change Stage 2 analytics. Existing model artifacts and database rows must be handled through a safe, explicit migration/rebuild strategy; do not delete user data or volumes as a shortcut.
