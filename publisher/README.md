# Publisher

This package implements Client 1: a publisher that replays the supplied Stage 2 JSONL event stream to the configured MQTT topics.

## Behavior

- Validates each source record and routes `station_status`, `trip_started`, and `trip_ended` events to the configured `idc/fcXX/...` topic.
- Publishes the records in file order, in batches of `REPLAY_BATCH_SIZE` (default 10), with batch starts `REPLAY_BATCH_INTERVAL_SECONDS` apart (default 2 s). Payloads and source timestamps are unchanged. The pacing is a simulation rhythm, not the historical intervals. If acknowledgements are slow, later batches are delayed rather than sent in a burst. The publisher stops at end of file and does not restart automatically.
- Publishes with QoS 1 over TLS and validates the broker certificate against the configured CA.
- Validates each whole batch before publishing it. The checkpoint is saved only after every message in the batch has a broker acknowledgement. A crash or failed acknowledgement can re-send at most one batch, and the processor uses idempotent event keys. A broker acknowledgement does not mean the processor has stored the event.
- Holds an exclusive OS lock on `<checkpoint>.lock` while replaying. A second instance with the same checkpoint exits with code 3 without publishing.
- When `--session` is supplied, publishes a separate active-trip snapshot after each acknowledged batch on `idc/fcXX/trips/active`. The list contains observed starts not yet followed by an end in this replay, so it cannot include trips that started before the online file. On resume it is reconstructed from the checkpointed file prefix. Snapshots are historical, not current bike positions.
- The subscriber validates and stores snapshots separately from source events. The station map shows the latest publisher snapshot for a selected session, or derives trips from stored events if no snapshot is available. Event-derived and publisher states can differ if events were rejected or conflicted. Snapshot publication and persistence can be delayed by broker acknowledgments or processing.

The source payload is passed through without inventing fields. Topic and station consistency are checked before publishing.

## Run with Compose

Set `GROUP_NUMBER` (and optionally `REPLAY_BATCH_SIZE` / `REPLAY_BATCH_INTERVAL_SECONDS`, or the `--batch-size` / `--batch-interval` options) in the root `.env`. The publisher starts with the rest of the stack:

```powershell
docker compose up -d --build
docker compose restart publisher   # replay again from line 1 as a new session
```

With `REPLAY_NEW_SESSION=true` (the default, or `--new-session`), every start generates a new session UUID and replays from line 1. That run uses its own checkpoint, holds the main checkpoint lock, and deletes checkpoint files of earlier sessions that are not running. With `REPLAY_SINGLE_SESSION=true` (the default), the processor keeps only the newest session's links and snapshots, while stored events are kept. A Compose restart of the processor also restarts the publisher. The container exits at end of file and is not restarted automatically.

The container waits for the processor and broker health checks. Checkpoints are stored in the Compose `publisher_checkpoint` volume. To use the single persistent checkpoint, which resumes and does not repeat a completed replay, or to intentionally replace it and restart from the first line:

```powershell
docker compose run --build --rm -e REPLAY_NEW_SESSION=false publisher
docker compose run --rm -e REPLAY_NEW_SESSION=false publisher python -m publisher --reset
```

The checkpoint is bound to the dataset contents and group; pacing can change between runs. Progress is logged per batch (`Batch acknowledged by broker: lines a-b of N …`). See the root [README](../README.md) for first-time setup, progress checks, and integration details.

## Run from a host or remote client

The Compose publisher uses the internal service name `mosquitto` and container port `1883`; do not change these for container-to-container traffic. A publisher run outside Compose must set `MQTT_HOST` to the broker's reachable host and `MQTT_PORT` to its published host port (`MQTT_HOST_PORT`, 1883 by default). For local-only access use `127.0.0.1`; remote access requires the explicit `MQTT_BIND=0.0.0.0` opt-in, firewall restrictions, valid credentials/ACLs, and certificate validation against a matching broker SAN. Supply the trusted CA and password file using the existing `MQTT_CA_CERT` and `MQTT_PASSWORD_FILE` settings.
