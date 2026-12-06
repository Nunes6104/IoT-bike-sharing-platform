# Publisher

This package implements Client 1: a publisher that replays the supplied Stage 2 JSONL event stream to the configured MQTT topics.

## Behavior

- Validates each source record and routes `station_status`, `trip_started`, and `trip_ended` events to the configured `idc/fcXX/...` topic.
- Uses the source timestamps to preserve relative inter-message intervals, divided by `REPLAY_SPEED`.
- Publishes with QoS 1 over TLS and validates the broker certificate against the configured CA.
- Persists a checkpoint after each batch of 100 broker-acknowledged messages and at end of file. A crash can replay up to 99 already-acknowledged events; the processor uses idempotent event keys.
- When `--session` is supplied, publishes a separate active-trip snapshot approximately every two wall-clock seconds and once at the end, on `idc/fcXX/trips/active`. Original events still follow their scaled source intervals. The list contains observed starts not yet followed by an end in this replay, so it cannot include trips that started before the online file. On resume it is reconstructed from the checkpointed file prefix. Snapshots are historical, not current bike positions.
- The subscriber validates and stores snapshots separately from source events. The station map shows the latest publisher snapshot for a selected session, or derives trips from stored events if no snapshot is available. Event-derived and publisher states can differ if events were rejected or conflicted. Snapshot publication and persistence can be delayed by broker acknowledgments or processing.

The source payload is passed through without inventing fields. Topic and station consistency are checked before publishing.

## Run with Compose

Set `GROUP_NUMBER` and `REPLAY_SPEED` in the root `.env`, then run:

```powershell
docker compose --profile replay run --build --rm publisher
```

The publisher container waits for the processor and broker health checks. Its checkpoint is stored in the Compose `publisher_checkpoint` volume. To intentionally replace that checkpoint and restart from the first line:

```powershell
docker compose --profile replay run --rm --entrypoint python publisher -m publisher --reset
```

The checkpoint is bound to the dataset contents, group, and speed. See the root [README](../README.md) for first-time setup and integration details.

## Run from a host or remote client

The Compose publisher uses the internal service name `mosquitto` and container port `1883`; do not change these for container-to-container traffic. A publisher run outside Compose must set `MQTT_HOST` to the broker's reachable host and `MQTT_PORT` to its published host port (`MQTT_HOST_PORT`, 1883 by default). For local-only access use `127.0.0.1`; remote access requires the explicit `MQTT_BIND=0.0.0.0` opt-in, firewall restrictions, valid credentials/ACLs, and certificate validation against a matching broker SAN. Supply the trusted CA and password file using the existing `MQTT_CA_CERT` and `MQTT_PASSWORD_FILE` settings.
