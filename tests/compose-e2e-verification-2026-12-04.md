# Compose end-to-end verification — 2026-12-04

## Environment and isolation

- Windows host using Docker Engine 29.9.3 and Docker Compose 5.7.0; Linux containers were `linux/amd64`.
- Ran project `compose-e2e-20261204` with the port override in [`compose-e2e.override.yml`](compose-e2e.override.yml). The existing `iot` project stayed running and its volumes were not modified.
- Reused the checkout's existing `.env` and `.local` credentials/certificates read-only. This was not a clean checkout, so local provisioning from scratch was not exercised.
- Built processor, publisher, ML processor, and dashboard images from the current worktree. The database and Mosquitto images started successfully.

## Commands used

The following PowerShell sequence creates a unique Compose project and avoids the normal dashboard/MQTT host ports:

```powershell
$project = "e2e-$([guid]::NewGuid().ToString('N').Substring(0,8))"
$compose = @(
  'compose', '--env-file', '.env',
  '-f', 'docker-compose.yml',
  '-f', 'tests/compose-e2e.override.yml',
  '-p', $project
)
docker @compose config --quiet
docker @compose up -d --build --wait database mosquitto processor dashboard
docker @compose exec -T processor python -m processor load-offline `
  --stations /app/dataset-IdC-2627/stations.json `
  --schema /app/database/schema.sql `
  /app/dataset-IdC-2627/stage1_offline.jsonl
docker @compose up -d --build --wait ml-processor
$env:REPLAY_SPEED = '1000000'
docker @compose --profile replay run --rm publisher
```

Wait for the processor to drain MQTT messages before comparing database counts with publisher acknowledgements. To exercise data recovery without deleting test data:

```powershell
docker @compose restart processor
docker @compose down --timeout 30
docker @compose up -d --wait
```

Use a unique project name for each run. After recording results, `docker @compose --profile replay down --volumes` removes that project's disposable service and publisher-checkpoint volumes; include the replay profile so Compose sees the profile-only publisher volume. Do not use it with a normal project name or when its data must be retained.

## Results

| Check | Result | Observed evidence |
|---|---|---|
| Compose parsing and image builds | **Passed** | `docker compose config --quiet` succeeded. Processor, publisher, ML processor, and dashboard images built. |
| Service health, dependencies, volumes | **Passed** | All five cloud services became healthy. Database, Mosquitto, and dashboard used project-prefixed named volumes; publisher checkpoint used its own project-prefixed volume. All five containers reported `unless-stopped`. |
| MQTT TLS and authentication | **Passed** | Authenticated TLS publish with the configured CA succeeded on TLS port 1883. An unrelated certificate and plaintext MQTT connections were rejected. |
| MySQL TLS | **Passed** | `VERIFY_IDENTITY` query succeeded and reported cipher `TLS_AES_128_GCM_SHA256`. An unrelated CA and disabled TLS were rejected. |
| Processor API and dashboard HTTPS/auth | **Passed** | From the dashboard container, the trusted-CA API request with bearer token returned 200 and 83 stations; missing token returned 401; wrong CA and plaintext HTTP failed. Dashboard HTML returned 200 with Basic Auth; missing credentials returned 401; wrong CA and plaintext HTTP were rejected. |
| Stage 1 bulk import and ML gate | **Passed** | Imported 83 stations and all 53,724 events (53,243 valid, 481 warnings, 0 rejected, 0 conflicts). Reimport processed all 53,724 as duplicates without conflicts. Import status was `complete` for sequences 1–53,724. ML subsequently trained and became healthy. |
| Stage 2 replay and persistence | **Passed** | Publisher acknowledged 19,856 messages using test speed 1,000,000x. After subscriber drain, `online_events` held all 19,856 unique sequences 53,725–73,580: 6,722 status, 6,565 starts, and 6,569 ends; 19,736 valid and 120 warnings; 0 rejected MQTT payloads and 0 conflicts. Stage 1 remained at 53,724 rows in `events`. |
| Dashboard-backed data and empty ranges | **Passed** | For 20–23 March 2024, analytics returned 3 daily buckets, 6,563 completed trips, and USD 13,331.00 estimated fares. The station snapshot contained 83 stations and 2 active Stage 2 trips. The trained model was K-means with 3 clusters; the date-filtered profile API returned 249 profiles, 9 cluster-evolution rows, and 27 flags. An out-of-range request returned zero trips and zero profiles. |
| Controlled restart and persistence | **Passed** | Processor restart returned healthy. Graceful `down` (without volume deletion) and full `up --wait` brought all five services back healthy. Counts remained 83 stations, 53,724 Stage 1 events, 19,856 online events, 1 model, and 830 persisted profiles. Re-running the publisher after stack recreation acknowledged 0 new messages, confirming checkpoint persistence. |
| Automatic recovery after an unexpected process crash | **Not verified** | The configured `unless-stopped` policy was observed, but this run did not establish an unplanned process crash followed by automatic recovery. Do not treat the policy setting alone as proof. |
| Interactive browser rendering | **Not run** | The dashboard's authenticated HTTPS page and its database-backed API responses were checked, but no browser-driven chart/rendering assertion was performed. |

The first post-replay database sample contained 10,089 online rows while the subscriber was still draining; subsequent checks reached 19,856. Publisher QoS 1 acknowledgements are broker acknowledgements, not proof of processor persistence.

## Environment limitations

- Windows `curl.exe` could not complete its revocation-status lookup for the local development certificate. Certificate validation was not disabled: the dashboard checks used Python's TLS context with the configured CA, and the processor API checks used Node TLS with the mounted CA.
- The high replay multiplier shortened this verification run; it does not demonstrate ordinary wall-clock replay timing. Existing publisher tests cover replay interval scaling.
- Stage 2 records are historical dataset events. Active trips and station reports in this run are replay-derived, not live rider or present-day station observations.
