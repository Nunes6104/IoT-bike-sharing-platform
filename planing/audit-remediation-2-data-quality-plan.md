# Audit remediation plan: consistent data-quality policy and diagnostics

## Problem

The project preserves warning-bearing source records, but unusual trip durations are not explicitly flagged, conflicting completed-trip identifiers are treated differently by analytics and ML, and stale status or unexplained inventory changes are not surfaced as diagnostics.

## Scope

Make data-quality decisions explicit and consistent while preserving source payloads. Do not silently discard events, infer missing status as zero, or fabricate rebalancing events. Diagnostics must distinguish evidence from inference.

## Implementation tasks

1. Review actual source fields, existing validation reasons, analytics inclusion rules, and ML feature filtering before changing policy.
2. Define and document defensible short/long duration warning thresholds. Keep the raw event, record the reason, and specify whether each downstream metric includes it.
3. Align completed-trip conflict handling between analytics and ML. Select a deterministic, auditable policy for multiple payloads sharing a `ride_id`; preserve conflicts for investigation.
4. Add cautious stale-status and inventory-change diagnostics using only observed timestamps, station-status values, and trip records. Expose unknowns rather than interpreting missing updates as zero availability.
5. Document inclusion/exclusion and warning behavior for trip totals, fare/energy, station metrics, and ML profiles.
6. Add focused tests for threshold boundaries, missing station/status data, duplicate/conflicting rides, and diagnostics with insufficient observations.

## Likely files

- `processor/validation.py`
- `processor/analytics.py`
- `processor/station_snapshot.py`
- `ml_processor/features.py`
- Related README documentation
- `tests/test_validation.py`, `tests/test_analytics.py`, `tests/test_event_store.py`, and `tests/test_ml_processor.py`

## Acceptance criteria

- Unusual durations receive explicit, tested quality reasons without losing raw source records.
- Conflicting ride payloads have one documented policy and cannot be counted inconsistently across analytics and ML.
- Missing/stale status remains unknown; diagnostics communicate report age and only supported inventory anomalies.
- No synthetic rebalancing records or unsupported operational claims are introduced.
- Tests establish warning boundaries and downstream inclusion behavior, and documentation matches runtime behavior.

## Boundaries

The brief does not define duration cutoffs or a stale-status interval. Select any thresholds only after reviewing the data and document them as implementation policy, not as mandatory PDF values. Do not infer elapsed time empty/full from sparse state-change reports.
