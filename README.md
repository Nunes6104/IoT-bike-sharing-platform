# Bike-Sharing IoT Platform

Docker Compose project for the supplied Jersey City and Hoboken bike-share dataset. It includes a MySQL database, TLS-enabled Mosquitto broker, Python event processor, dedicated station-profiling service, online replay publisher, and Node-RED operator dashboard.

## Current functionality

- Loads station reference data and Stage 1 JSONL events into MySQL.
- Keeps Stage 1 as an immutable offline baseline and stores Stage 2 MQTT events separately with duplicate protection and quarantine for rejected payloads.
- Replays Stage 2 JSONL events through MQTT in sequential batches (10 records every 2 seconds by default) with an acknowledgment-based checkpoint.
- Serves a date-filtered dashboard with trip, energy, fare, duration, time-of-day, and station-demand charts and detailed tables.
- Shows a station availability map with the latest committed status reports and unknown status for stations without observations.
- Shows per-station report freshness and compares observed bikes, disabled bikes, docks, and disabled docks with reference capacity. Missing fields remain unknown; stale reports and inventory/capacity differences are called out explicitly.
- Shows Stage 2 trip starts with no later matching end on the station map, refreshed with the latest station snapshot.
- Trains a versioned unsupervised station-profile model from Stage 1 and refreshes Stage 2 daily cluster assignments and explainable operational flags.
- Combines the fixed Stage 1 baseline with only the Stage 2 records received through MQTT for dashboard analytics, station status, active trips, and online ML profiles.
- Uses TLS for MQTT on port **1883**, MySQL connections, and the dashboard-to-processor API. Port 1883 is explicitly configured as TLS, not plaintext.

The dashboard reports completed trips from `trip_ended` events, grouped by source-local trip start time. Its end date is exclusive. Energy coverage is shown explicitly when coordinates are unavailable; missing station updates are not interpreted as zero bikes or docks. Map freshness is measured against the newest committed event in the combined stream; a station report is marked stale at 30 minutes, using the existing snapshot policy. Inventory diagnostics compare `num_bikes_available + num_bikes_disabled + num_docks_available + num_docks_disabled` with the station reference `capacity`; e-bikes are already included in available bikes. A matching total is not a guarantee of present-day availability: the map shows committed historical/replay reports, not live bike positions. Its Stage 2 open-trip table shows trip starts with no later matching end in the replay stream; historical replay timestamps and incomplete source records mean these are not guaranteed present-day riders. The profile page presents station/day cluster assignments and rule-based flags; it does not provide rebalancing recommendations.

## Repository map

| Folder | Purpose |
|---|---|
| [processor/](processor/README.md) | Validation, persistence, MQTT subscriber, analytics API |
| [publisher/](publisher/README.md) | Stage 2 MQTT replay client |
| [database/](database/README.md) | MySQL schema and versioned migrations |
| [dashboard/](dashboard/README.md) | Node-RED operator page and HTTPS API proxy |
| [mosquitto/](mosquitto/README.md) | MQTT broker TLS and access-control configuration |
| [infrastructure/](infrastructure/README.md) | Local TLS certificate and credential provisioning |
| [tests/](tests/README.md) | Unit and dataset-backed tests |
| [ml_processor/](ml_processor/README.md) | Stage 1 model evaluation, Stage 2 assignments, and operational flags |
| [planing/](planing/) | Milestone plans retained from earlier project work |

## Dataset

The supplied [dataset-IdC-2627/](dataset-IdC-2627/) contains `stations.json` (83 stations), `stage1_offline.jsonl` (13–19 March 2024; 53,724 records), and `stage2_online.jsonl` (20–22 March 2024; 19,856 records). Source timestamps carry the UTC−04:00 offset. Event field names and validation rules are based on these supplied records.

For the dashboard's exclusive end filter, use these source-local ranges:

| Data | From (UTC−04:00) | Until, exclusive (UTC−04:00) |
|---|---|---|
| Stage 1 offline, 13–19 March | 13/03/2024 00:00 | 20/03/2024 00:00 |
| Stage 2 historical MQTT replay, 20–22 March | 20/03/2024 00:00 | 23/03/2024 00:00 |
| Both stages | 13/03/2024 00:00 | 23/03/2024 00:00 |

## First-time local setup

Prerequisites: Docker Desktop with Compose, Python 3.11 or later, and OpenSSL. Run from the repository root in PowerShell:

```powershell
Copy-Item .env.example .env
# Edit .env and set GROUP_NUMBER to your assigned two-digit group.
python infrastructure\setup_local.py
docker compose up -d --build
docker compose up -d --wait processor
```

The setup script reads `GROUP_NUMBER` from `.env`, creates local-only credentials and development certificates in `.local/`, and refuses to overwrite an existing `.local/` directory. It uses Docker to generate broker and dashboard password hashes. Do not commit `.local/` or its keys/passwords. The ML service intentionally remains unhealthy until the Stage 1 load is verified; wait only for `processor` before loading the dataset, then the ML service becomes healthy after its next successful refresh.

MQTT topics use the configured group, for example `idc/fcXX/status/<station_id>`, `idc/fcXX/trips/started`, and `idc/fcXX/trips/ended`. The Compose MQTT listener is TLS on container port 1883 and binds to loopback by default for local-only access. `MQTT_HOST_PORT` selects the host-side port (1883 by default); container-to-container clients continue to use `mosquitto:1883`. To allow remote clients, explicitly set `MQTT_BIND=0.0.0.0` in `.env`; do so only on a trusted, firewalled network. Remote clients connect to `MQTT_HOST_PORT` and still need valid broker credentials, topic ACL permissions, a trusted CA, and a broker certificate whose SAN matches the hostname or IP they use.

The Node-RED page is at **https://localhost:1880/bike-sharing**. The editor and HTTP flows require basic authentication (`admin`); the generated password is in `.local/dashboard/admin.password`. The browser must trust `.local/certs/ca.crt` to avoid a certificate warning.

The station map is available at **https://localhost:1880/bike-sharing/map**. Analytics and map pages refresh sequentially every 2 seconds while active, pause while the browser tab is hidden, retain the last successful view on failures, and retry transient errors. English and Portuguese (Portugal) labels are available without a page reload. Analytics filters allow dates in March 2024 only; displayed results use `dd/mm/yyyy hh:mm` and the source UTC−04:00 offset, while native date/time filter formatting depends on the browser.

Station profiles are available at **https://localhost:1880/bike-sharing/profiles**. They refresh every 30 seconds and use the selected date range by local calendar day. The dedicated ML service refreshes persisted profiles every `ML_REFRESH_SECONDS` (default 60 seconds); it trains only after the full supplied Stage 1 import is verified. If the Stage 2 replay is still running, the service updates the affected daily profiles on its next refresh.

After changing processor, ML, or dashboard code, run `docker compose up -d --build --wait processor ml-processor dashboard` to replace outdated images. Port 8765 is not a project service. The dashboard reads committed data from the processor and database, not directly from Mosquitto; Stage 2 MQTT messages appear only when the replay publisher is running or has already published them. The publisher starts with `docker compose up` and replays from line 1 as a new session each time; see [Replay Stage 2](#replay-stage-2).

Leaflet JavaScript/CSS assets are installed from the pinned `dashboard/package-lock.json` during the dashboard image build and served locally. Street tiles come from OpenStreetMap over HTTPS with visible attribution. Using the tile service requires internet and reveals the browser IP and viewed map area to that provider; the dashboard sends no application data or credentials to it. If tiles are unavailable, station locations and the accessible station list remain available.

## Load Stage 1 data

The running processor container has the dataset and schema mounted. Run:

```powershell
docker compose exec -T processor python -m processor load-offline `
  --stations /app/dataset-IdC-2627/stations.json `
  --schema /app/database/schema.sql `
  /app/dataset-IdC-2627/stage1_offline.jsonl
```

The loader uses the mounted database password and CA certificate. It stores valid and warning-bearing records, quarantines invalid records with their source location, and records changed-payload sequence conflicts rather than overwriting the first event. Re-running an unchanged file is safe.

## Replay Stage 2

The publisher simulates near-real-time delivery. It sends the online file in its original order, in batches of `REPLAY_BATCH_SIZE` records (default `10`), with batch starts `REPLAY_BATCH_INTERVAL_SECONDS` apart (default `2`). Payloads and their `timestamp` values are sent unchanged. The historical source time (20–22 March 2024, UTC−04:00) is therefore separate from the accelerated wall-clock simulation rhythm. Source intervals no longer control pacing. This deliberately replaces the original-interval replay described in the project brief. A full replay of about 19,900 events takes roughly 66 minutes with the defaults. If broker acknowledgements are slow, the next batch is delayed; missed batches are not sent in a burst.

The publisher is a normal Compose service. Every time it starts, it replays Stage 2 from line 1 as a **new replay session** (`REPLAY_NEW_SESSION=true`, the default). This happens on `docker compose up -d`, and also on `docker compose restart processor` or any other Compose restart of the processor, which restarts the publisher too. Only one replay session is kept (`REPLAY_SINGLE_SESSION=true` on the processor, the default). When the first event of a new session is stored, the processor removes the previous sessions' membership rows and active-trip snapshots. This happens in the same transaction, which is about one second after the publisher container starts, because the first batch is sent immediately. The removal is deliberately tied to that first delivery rather than to container start. The publisher has only MQTT credentials and no database access. A publisher that fails to connect or validate also leaves the previous session visible instead of an empty dashboard. The stored Stage 2 events are never deleted, so **All stored online events** keeps the combined data. The dashboard follows the current session by default, so the counts start near zero and grow:

```powershell
docker compose up -d --build
# Replay again from zero later without restarting everything else:
docker compose restart publisher
```

The publisher exits normally at end of file and is not restarted automatically (`restart: "no"`). The next start begins a new session and deletes the checkpoint files of earlier sessions that are not running. To keep every session for comparison instead, set `REPLAY_SINGLE_SESSION=false` in `.env` and recreate the processor.

To use the single persistent checkpoint instead, which resumes where it stopped and does not repeat a completed replay, set `REPLAY_NEW_SESSION=false` in `.env` or run:

```powershell
docker compose run --build --rm -e REPLAY_NEW_SESSION=false publisher
```

Check progress:

- In the publisher output (`docker compose logs -f publisher`), the first line names the new session. Each batch then logs `Batch acknowledged by broker: lines a-b of N, seq x-y, source time …`. At end of file it logs `End of file reached; the replay does not restart automatically` and exits with code 0.
- In `docker compose logs -f processor`, look for accepted or stored MQTT events.
- On the dashboard at https://localhost:1880/bike-sharing, the **Analytics** replay progress cards show the stored online count, latest committed sequence, and historical time. Both increase as batches are persisted.
- On the **Station map** at https://localhost:1880/bike-sharing/map, the latest committed station reports and active trips are shown.

Both pages query the API every 2 seconds. Opening or refreshing a page only reads data that the processor has already stored in `online_events`; it never starts, accelerates, or restarts the publisher.

Each batch is fully validated before any of it is published. Its persistent checkpoint advances only after every message in the batch has a QoS 1 broker acknowledgement. After a crash or failed acknowledgement, at most one batch (10 events by default) can be re-sent on the next run, and the processor's idempotent event keys prevent duplicates. A broker acknowledgement does not confirm that the processor has finished storing every message. The broker keeps queued QoS 1 messages for the persistent processor session, and ingestion remains idempotent because MQTT can redeliver. Wait for the subscriber to drain its queue and verify database counts before relying on the final aggregates. A completed checkpoint prevents an accidental second full replay with the persistent checkpoint. To intentionally reset that checkpoint and replay from the beginning:

```powershell
docker compose run --rm -e REPLAY_NEW_SESSION=false publisher python -m publisher --reset
```

Changing the dataset or group invalidates an existing checkpoint and requires an explicit reset. Batch size and interval can be changed between runs without a reset. Checkpoints from the previous speed-based publisher are migrated automatically.

Only one publisher can replay a given checkpoint at a time. Automatic sessions also hold the main checkpoint lock. As a result, two automatic or default replays never publish at the same time. A second instance, for example another `docker compose run` sharing the volume, exits with code 3 without publishing. The OS releases the lock if the process crashes. Explicit `--session <uuid>` runs are only locked against the same session.

Stage 2 is stored separately from Stage 1. After applying migration 004 to an existing installation, legacy Stage 2 rows remain in `events` for audit but are ignored by current dashboards and ML profiles. Repopulating the separate MQTT stream may require intentionally resetting the publisher checkpoint as shown above; confirm this is wanted first.

As the publisher replays the dataset, analytics and the station map refresh every 2 seconds; the profile page refreshes every 30 seconds, and the ML service recomputes the current Stage 2 profiles every 60 seconds by default. Stage 1 events and model training remain unchanged.

On the Analytics page, select the offline, online, or combined range from the table above. The default covers both. The replay progress cards show all stored Stage 1 events and the Stage 2 events in the selected replay scope, plus its highest committed sequence and historical source time, regardless of the date filter. During a new replay, an increasing online count or sequence demonstrates new session commits, not present-day activity. Duplicate deliveries within a session do not increase the count. An unchanged value does not establish whether the publisher is running: it may be waiting, finished, disconnected, or replaying duplicates. Trips are counted when their `trip_ended` event is committed and grouped by their start time; therefore not every MQTT event changes the completed-trip charts. The map shows the latest committed reports independently of date filters. Check `docker compose logs processor` and publisher output when progress does not change.

### Replay sessions without removing existing data

Automatic sessions are created on each publisher start, as described above. To choose the identifier yourself, for example to resume an interrupted session, start the publisher in a separate PowerShell terminal:

```powershell
$sessionId = [guid]::NewGuid().ToString()
Write-Host "Replay session: $sessionId"
docker compose run --build --rm -e REPLAY_NEW_SESSION=false publisher python -m publisher --session $sessionId
```

A session becomes visible on the dashboard after its first event is committed. **Replay session** on Analytics and Station map defaults to **Latest replay session (automatic)**. This follows the most recently created session, and its UUID is shown in the option. Before any session exists, it falls back to all stored online events. Selecting a specific UUID pins that session. **All stored online events** shows the combined Stage 2 view. These pages combine the offline baseline with only the selected session's events, so their counts and map change as it progresses. Right after a new publisher start, the previous session is shown until the new session's first batch is stored (a few seconds). The ML profiles page remains global and does not follow the session selection.

Session replays also publish a historical active-trip snapshot after each acknowledged batch (about every 2 wall-clock seconds) on `idc/fcXX/trips/active`; the processor stores each snapshot separately. The map displays the latest snapshot for the selected session and refreshes every 2 seconds. Only starts seen in the online file can appear; trips that began before it are unknown. Existing installations must add the new topic permissions to their broker ACL as described in the [Mosquitto setup](mosquitto/README.md#local-setup) before starting a new session.

Each session uses its own checkpoint and associates accepted MQTT deliveries with the original Stage 2 events without duplicating them. To resume an interrupted session, run the same command with the same UUID. A new UUID starts a new session. With `REPLAY_SINGLE_SESSION=true`, it also replaces the previous session's links and snapshots, but never the stored events. With `false`, earlier sessions are kept. This session-aware publisher sends an envelope containing the unmodified source JSON; older non-session publishers remain supported.

## Tests and operations

Install the processor dependencies if needed, then run:

```powershell
python -m pip install -r processor\requirements.txt
python -m pip install -r ml_processor\requirements.txt
python -m unittest discover -s tests -v
npm --prefix dashboard ci
npm --prefix dashboard test
docker compose config --quiet
docker compose ps
```

Useful logs: `docker compose logs processor`, `docker compose logs mosquitto`, and `docker compose logs dashboard`. Use `docker compose down` to stop services without deleting persistent data. Avoid `docker compose down -v` unless you explicitly intend to remove the database and other named volumes.

## Analytics and business assumptions

- The API accepts an explicitly UTC−04:00 `start` and `end` and `bucket=hour|day|week`; ranges are half-open and limited to 31 days.
- The authenticated `/api/stations/latest` endpoint returns reference stations and their latest committed non-rejected status independently of analytics date filters.
- Authenticated `/api/ml/model`, `/api/ml/profiles`, and `/api/ml/flags` endpoints expose the active model metadata, bounded daily assignments/evolution, and explainable flags.
- Weekly buckets start Monday at local midnight.
- Estimated e-bike energy is based on straight-line station distance at 15 Wh/km; classic-bike energy is zero. Missing coordinates leave e-bike energy unknown.
- Fare overage minutes round up; the e-bike surcharge applies to exact trip minutes; the final fare rounds half-up to cents. See [processor/calculations.py](processor/calculations.py) and [processor/README.md](processor/README.md).

## Milestones

- Dataset validation, Compose infrastructure, and Stage 1 persistence are implemented.
- MQTT Stage 2 replay, durable ingestion, calculations, and the historical dashboard are implemented.
- Stage 1 unsupervised profiling, Stage 2 daily assignments/evolution, and explainable underuse/occupancy flags are implemented. Model choice uses unlabeled clustering metrics and does not claim classification accuracy.
- The Stage 2 open-trip table and map are implemented; automatic rebalancing recommendations remain outside the current implementation.
