# Dashboard

The authenticated Node-RED service is the browser entry point for the operator dashboard. It serves the analytics page at `https://localhost:1880/bike-sharing`, the station map at `/bike-sharing/map`, locally built frontend assets, and same-origin proxies to the processor. Both the Node-RED editor and HTTP flows retain HTTPS and basic authentication.

## Pages and behavior

- **Analytics** combines the fixed Stage 1 offline baseline with Stage 2 events received through MQTT. It offers native calendar and time filters interpreted in the source timezone (UTC−04:00), hourly/daily/Monday-weekly buckets, and refreshes as replayed events arrive. Filters allow dates in March 2024 only; update the bounds if datasets from other months are added. The exclusive end must be at least one minute after the start; moving the start past the end adjusts the end. Manually entered values outside these limits are rejected. The latest selectable exclusive end is 31 March at 23:59, which covers the supplied dataset through 22 March but not the final minute of March. The browser determines the calendar input display and picker format.
- **Historical replay progress** on Analytics shows the total unique committed offline and online events across all dates, plus the highest online sequence and its source time. An increase indicates new commits; a constant count does not prove whether the publisher is running, and duplicate deliveries do not increase it. These are historical March 2024 events, not current bike positions.
- **Replay session** defaults to **Latest replay session (automatic)**. The API resolves `session=latest` to the most recently created session and shows its UUID in the option, so each new publisher start is shown growing from zero. By default only one session is kept (`REPLAY_SINGLE_SESSION=true`), so the list contains the current session and **All stored online events**, which shows the combined Stage 2 data. Selecting a specific session pins it. The offline baseline remains included. A session appears after its first event is committed. ML profiles remain global and are not filtered by this selection. See [replay sessions](../README.md#replay-sessions-without-removing-existing-data) for starting or resuming a session.
- **Station map** displays reference station locations and the latest committed status from the fixed Stage 1 baseline plus Stage 2 events received through MQTT. It is independent of analytics filters and does not infer a status from trips or missing updates. The station list and details remain usable without map tiles.
- **Station diagnostics** shows per-station freshness relative to the newest committed event, missing/stale report counts, the last reported inventory fields, and whether their combined count matches the reference capacity. The existing snapshot policy marks reports stale at 30 minutes. Inventory totals use available bikes, disabled bikes, available docks, and disabled docks; available e-bikes are a subset of available bikes and are not added again. Missing fields are unknown, and all values are historical/replay observations that may not describe current physical inventory.
- **Active trips** on the station map shows the most recent publisher snapshot when a session with snapshots is selected. Otherwise it derives Stage 2 starts without a later matching end from stored events. Publisher snapshots are persisted separately after each acknowledged batch (about every 2 seconds) during session replay, and the map polls every 2 seconds. The source and historical watermark are shown; incomplete source records and trips that started before the online file mean the result is not a guarantee of a present-day rider. Publisher snapshots can differ from accepted events.
- **Station profiles** shows the fixed Stage 1 model and baseline profiles plus Stage 2 cluster assignments recomputed from MQTT events received so far. The profile page refreshes every 30 seconds; the ML service refreshes online profiles every 60 seconds by default. Dedicated local-date controls select a 1–31 day range in the supplied period; the end date is exclusive.
- The cluster summary uses the latest day with profiles in the selected range. It reports simple, unweighted means across stations with known values; empty/full are shares of reported observations, not time. Cluster IDs are model labels and are not given invented descriptive names.
- Analytics and map pages poll only while active, 2 seconds after each completed request (profiles: 30 seconds). Polling only reads from the API with GET requests; opening or refreshing a page never starts, accelerates, or restarts the publisher. Polling pauses while the browser tab is hidden. Background refreshes retain last successful results, show failures explicitly, and retry transient failures with bounded backoff.
- The connection status reports browser-observed request/JSON and DOM/SVG render durations separately.
- The English and Portuguese (Portugal) language toggle updates labels without reloading or fetching data. Only the language preference is stored locally.

Displayed results use the fixed source UTC−04:00 offset and `dd/mm/yyyy hh:mm`; native date/time input formatting depends on the browser. API timestamps retain explicit ISO offsets. The dashboard does not display live bicycle positions or claim that historical reports describe current physical availability. Freshness compares a station report timestamp to the newest event timestamp in the combined Stage 1/Stage 2 stream, not to the browser's wall clock.

Use 13/03/2024 00:00–20/03/2024 00:00 for offline data, 20/03/2024 00:00–23/03/2024 00:00 for the online replay, or 13/03/2024 00:00–23/03/2024 00:00 for both. All times are UTC−04:00 and the end is exclusive. See the [root README](../README.md#load-stage-1-data) for loading Stage 1 and [starting the replay](../README.md#replay-stage-2). Completed-trip charts change only when corresponding trip ends have been stored and their start times fall in the selected range.

## Charts and data

Responsive SVG charts show member/casual trip trends, known e-bike energy, estimated fare, average and total duration, time-of-day counts, station demand, and observed empty/full update shares. Detailed trend and station tables remain available alongside the charts. Missing energy and unobserved station reports remain unknown, not zero. Energy, fare, and aggregation rules are owned by the processor.

The Leaflet library is installed from the pinned dashboard dependency lockfile and served locally. OpenStreetMap street tiles are fetched over HTTPS and attributed on the map. Tile requests reveal the browser IP and map viewport to the tile provider; no application payload or service credentials are sent to it. Internet access is required for street tiles.

One measured local in-memory SQLite run loaded the supplied 53,724 Stage 1 events, then took 1.814 seconds for analytics aggregation and 0.282 seconds to read and assemble an 83-station snapshot. These are local processor-service timings, not MySQL or end-to-end HTTPS measurements; the dashboard displays actual request and render timings at runtime. No query cache was added based on this single local measurement.

## Run and test

The root setup builds the dashboard image as part of Compose:

```powershell
docker compose up -d --build --wait
```

Open `https://localhost:1880/bike-sharing` and authenticate with user `admin`; the generated password is stored in `.local/dashboard/admin.password`. Trust `.local/certs/ca.crt` in the browser for the local development certificate.

Run the dependency-free frontend logic tests with Node.js:

```powershell
npm --prefix dashboard ci
npm --prefix dashboard test
```

Node-RED serves only the fixed allowlisted assets in its HTTP flows. It proxies `/api/analytics`, `/api/stations/latest`, and the authenticated `/api/ml/*` routes to fixed processor HTTPS endpoints and keeps the bearer token server-side. The profile tables show station/day feature data; missing distances and unobserved occupancy remain unknown.
