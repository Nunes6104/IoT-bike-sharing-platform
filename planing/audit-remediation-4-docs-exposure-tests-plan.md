# Audit remediation plan: network defaults, documentation, and test discovery

## Problem

The audit found that MQTT publishes on all interfaces by default, root documentation contains a stale statement that conflicts with the implemented active-trip UI, and the dataset-backed loader check is a standalone function that normal unittest discovery does not run.

## Scope

Close these narrow security/usability/evidence gaps without changing the service architecture or introducing unrelated features.

## Implementation tasks

1. Review how Compose consumes the MQTT host-bind setting and how local versus remote publisher clients connect.
2. Choose a loopback-only default for local-only use, if compatible with the existing setup. Keep remote exposure an explicit documented opt-in and retain TLS, broker authentication, and topic ACLs.
3. Correct the stale README statement so dashboard/active-trip status matches the current implementation.
4. Convert the dataset-backed loader check into a discoverable test using repository conventions, or provide a documented test command that is actually run by the established test process.
5. Run the focused security/configuration and loader tests, then the documented relevant test suites.

## Likely files

- `.env.example`
- `docker-compose.yml`
- `README.md`
- `tests/test_loader_local.py`
- `tests/README.md`

## Acceptance criteria

- Local MQTT exposure defaults to loopback where the platform supports it; remote binding is deliberate and documented.
- TLS, authentication, and ACL configuration remain enabled and unchanged in security strength.
- Root documentation no longer contradicts the implemented dashboard.
- The documented test workflow executes the dataset-backed loader check reproducibly.
- Relevant tests pass, and no credentials or private certificates are added to tracked files.

## Boundaries

Do not silently break legitimate remote-client setups; document the required override and network implications. Keep test data isolated and avoid destructive database or volume operations.
