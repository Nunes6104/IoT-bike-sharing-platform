"""Tests for durable Stage 1 completion evidence and restart-safe gating."""

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import URL, create_engine, text

import processor.stage1_import as stage1_import
from processor.event_store import EventStore
from processor.offline_loader import OfflineLoader
from processor.validation import load_station_ids


class Stage1ImportGateTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.root = Path(self.tempdir.name)
        self.stations_path = self.root / "stations.json"
        self.events_path = self.root / "stage1.jsonl"
        self.stations = [{
            "station_id": "JC115",
            "station_uuid": "test-station-115",
            "name": "JC115",
            "city": "Jersey City",
            "capacity": 20,
            "lat": 40.7,
            "lon": -74.0,
        }]
        self.events = [
            {"seq": 1, "type": "station_status", "ts": "2024-03-13T00:00:00-04:00"},
            {"seq": 2, "type": "trip_started", "ts": "2024-03-13T01:00:00-04:00"},
        ]
        self.stations_path.write_text(json.dumps(self.stations), encoding="utf-8")
        self.events_path.write_text(
            "".join(json.dumps(event) + "\n" for event in self.events),
            encoding="utf-8",
            newline="",
        )
        self.event_hash = hashlib.sha256(self.events_path.read_bytes()).hexdigest()
        self.station_hash = hashlib.sha256(self.stations_path.read_bytes()).hexdigest()
        self.engine = create_engine("sqlite:///:memory:")
        self.addCleanup(self.engine.dispose)
        with self.engine.begin() as connection:
            connection.execute(text("""
                CREATE TABLE stage1_import_status (
                    id INTEGER PRIMARY KEY, dataset_sha256 TEXT NOT NULL,
                    stations_sha256 TEXT NOT NULL, expected_event_count INTEGER NOT NULL,
                    expected_sequence_start INTEGER NOT NULL,
                    expected_sequence_end INTEGER NOT NULL, status TEXT NOT NULL,
                    verified_event_count INTEGER, verified_sequence_start INTEGER,
                    verified_sequence_end INTEGER, started_at TIMESTAMP,
                    completed_at TIMESTAMP
                )
            """))
            connection.execute(text("""
                CREATE TABLE events (
                    seq INTEGER PRIMARY KEY, payload TEXT NOT NULL,
                    validation_status TEXT NOT NULL
                )
            """))
            connection.execute(text("""
                CREATE TABLE stations (
                    station_id TEXT PRIMARY KEY, payload TEXT NOT NULL
                )
            """))
        self.manifest_patch = patch.multiple(
            stage1_import,
            STAGE1_DATASET_SHA256=self.event_hash,
            STAGE1_STATIONS_SHA256=self.station_hash,
            STAGE1_EVENT_COUNT=2,
            STAGE1_SEQUENCE_START=1,
            STAGE1_SEQUENCE_END=2,
            STAGE1_STATION_COUNT=1,
        )
        self.manifest_patch.start()
        self.addCleanup(self.manifest_patch.stop)

    def _insert_source_rows(self, event_count=2):
        with self.engine.begin() as connection:
            for event in self.events[:event_count]:
                connection.execute(
                    text(
                        "INSERT INTO events (seq, payload, validation_status) "
                        "VALUES (:seq, :payload, 'valid')"
                    ),
                    {
                        "seq": event["seq"],
                        "payload": json.dumps(event) + "\n",
                    },
                )
            for station in self.stations:
                connection.execute(
                    text(
                        "INSERT INTO stations (station_id, payload) "
                        "VALUES (:station_id, :payload)"
                    ),
                    {
                        "station_id": station["station_id"],
                        "payload": json.dumps(station),
                    },
                )

    def test_partial_import_never_completes(self):
        stage1_import.start_stage1_import(self.engine)
        self._insert_source_rows(event_count=1)

        self.assertFalse(
            stage1_import.complete_stage1_import(
                self.engine, self.stations_path, self.events_path
            )
        )
        complete, reason = stage1_import.stage1_import_status(self.engine)
        self.assertFalse(complete)
        self.assertIn("not complete", reason)

    def test_verified_import_requires_exact_sources_and_full_database_payloads(self):
        stage1_import.start_stage1_import(self.engine)
        self._insert_source_rows()

        self.assertTrue(
            stage1_import.complete_stage1_import(
                self.engine, self.stations_path, self.events_path
            )
        )
        complete, reason = stage1_import.stage1_import_status(self.engine)
        self.assertTrue(complete, reason)

    def test_restart_invalidates_marker_until_idempotent_load_is_verified_again(self):
        stage1_import.start_stage1_import(self.engine)
        self._insert_source_rows()
        self.assertTrue(
            stage1_import.complete_stage1_import(
                self.engine, self.stations_path, self.events_path
            )
        )

        stage1_import.start_stage1_import(self.engine)
        self.assertFalse(stage1_import.stage1_import_status(self.engine)[0])
        self.assertTrue(
            stage1_import.complete_stage1_import(
                self.engine, self.stations_path, self.events_path
            )
        )

    def test_completion_rejects_a_modified_station_payload(self):
        stage1_import.start_stage1_import(self.engine)
        self._insert_source_rows()
        with self.engine.begin() as connection:
            connection.execute(
                text("UPDATE stations SET payload = :payload WHERE station_id = 'JC115'"),
                {"payload": json.dumps({**self.stations[0], "capacity": 21})},
            )

        self.assertFalse(
            stage1_import.complete_stage1_import(
                self.engine, self.stations_path, self.events_path
            )
        )

    def test_unchanged_station_reference_upsert_keeps_verified_marker(self):
        stage1_import.start_stage1_import(self.engine)
        self._insert_source_rows()
        self.assertTrue(
            stage1_import.complete_stage1_import(
                self.engine, self.stations_path, self.events_path
            )
        )

        EventStore(self.engine, {"JC115"}).load_stations(self.stations_path)

        self.assertTrue(stage1_import.stage1_import_status(self.engine)[0])

    def test_changed_station_reference_invalidates_verified_marker(self):
        stage1_import.start_stage1_import(self.engine)
        self._insert_source_rows()
        self.assertTrue(
            stage1_import.complete_stage1_import(
                self.engine, self.stations_path, self.events_path
            )
        )
        changed_path = self.root / "stations-updated.json"
        changed_path.write_text(
            json.dumps([{**self.stations[0], "capacity": 21}]), encoding="utf-8"
        )

        EventStore(self.engine, {"JC115"}).load_stations(changed_path)

        complete, reason = stage1_import.stage1_import_status(self.engine)
        self.assertFalse(complete)
        self.assertIn("not complete", reason)

    def test_added_station_reference_invalidates_verified_marker(self):
        stage1_import.start_stage1_import(self.engine)
        self._insert_source_rows()
        self.assertTrue(
            stage1_import.complete_stage1_import(
                self.engine, self.stations_path, self.events_path
            )
        )
        added_station = {
            **self.stations[0],
            "station_id": "JC116",
            "station_uuid": "test-station-116",
            "name": "JC116",
        }
        changed_path = self.root / "stations-added.json"
        changed_path.write_text(
            json.dumps([*self.stations, added_station]), encoding="utf-8"
        )

        EventStore(self.engine, {"JC115", "JC116"}).load_stations(changed_path)

        complete, reason = stage1_import.stage1_import_status(self.engine)
        self.assertFalse(complete)
        self.assertIn("not complete", reason)

    def test_process_crash_mid_load_retries_without_completion_or_duplicates(self):
        stations_path = self.root / "stations-crash-test.json"
        events_path = self.root / "events-crash-test.jsonl"
        stations_path.write_text(json.dumps(self.stations), encoding="utf-8")
        event_lines = []
        for sequence in range(1, 502):
            event_lines.append(json.dumps({
                "type": "trip_started",
                "ts": "2024-03-13T01:00:00-04:00",
                "ride_id": f"ride-{sequence}",
                "rideable_type": "classic_bike",
                "member_casual": "member",
                "start_station_id": "JC115",
                "start_lat": None,
                "start_lng": None,
                "seq": sequence,
            }))
        events_path.write_text("\n".join(event_lines) + "\n", encoding="utf-8")

        database_path = self.root / "crash-recovery.sqlite"
        persistent_engine = create_engine(URL.create("sqlite", database=str(database_path)))
        with persistent_engine.begin() as connection:
            connection.execute(text("""
                CREATE TABLE stage1_import_status (
                    id INTEGER PRIMARY KEY, dataset_sha256 TEXT NOT NULL,
                    stations_sha256 TEXT NOT NULL, expected_event_count INTEGER NOT NULL,
                    expected_sequence_start INTEGER NOT NULL,
                    expected_sequence_end INTEGER NOT NULL, status TEXT NOT NULL,
                    verified_event_count INTEGER, verified_sequence_start INTEGER,
                    verified_sequence_end INTEGER, started_at TIMESTAMP,
                    completed_at TIMESTAMP
                )
            """))
            connection.execute(text("""
                CREATE TABLE events (
                    seq INTEGER PRIMARY KEY, type TEXT NOT NULL,
                    ts_utc DATETIME NOT NULL, payload TEXT NOT NULL,
                    validation_status TEXT NOT NULL, validation_reason TEXT,
                    source_line_number INTEGER
                )
            """))
            connection.execute(text("""
                CREATE TABLE stations (
                    station_id TEXT PRIMARY KEY, payload TEXT NOT NULL
                )
            """))
        persistent_engine.dispose()

        crash_script = r'''
import hashlib
import os
import sys
from pathlib import Path
from sqlalchemy import URL, create_engine
from sqlalchemy.engine import Connection
import processor.stage1_import as gate
from processor.offline_loader import OfflineLoader
from processor.validation import load_station_ids

database, stations_path, events_path = map(Path, sys.argv[1:4])
stations = load_station_ids(stations_path)
gate.STAGE1_DATASET_SHA256 = hashlib.sha256(events_path.read_bytes()).hexdigest()
gate.STAGE1_STATIONS_SHA256 = hashlib.sha256(stations_path.read_bytes()).hexdigest()
gate.STAGE1_EVENT_COUNT = sum(1 for _ in events_path.open(encoding="utf-8"))
gate.STAGE1_SEQUENCE_START = 1
gate.STAGE1_SEQUENCE_END = gate.STAGE1_EVENT_COUNT
gate.STAGE1_STATION_COUNT = len(stations)
engine = create_engine(URL.create("sqlite", database=str(database)))
gate.start_stage1_import(engine)
loader = OfflineLoader(engine)
if loader.load_stations(stations_path) != 0:
    os._exit(22)
original_commit = Connection.commit
commits = 0
def commit_then_crash(connection):
    global commits
    original_commit(connection)
    commits += 1
    if commits == 1:
        os._exit(23)
Connection.commit = commit_then_crash
loader.load_events(events_path, stations)
os._exit(24)
'''
        result = subprocess.run(
            [
                sys.executable, "-c", crash_script, str(database_path),
                str(stations_path), str(events_path),
            ],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(result.returncode, 23, result.stderr)

        persistent_engine = create_engine(URL.create("sqlite", database=str(database_path)))
        with persistent_engine.connect() as connection:
            partial_count = connection.execute(
                text("SELECT COUNT(*) FROM events")
            ).scalar_one()
        self.assertEqual(partial_count, 500)
        self.assertFalse(stage1_import.stage1_import_status(persistent_engine)[0])

        dataset_hash = hashlib.sha256(events_path.read_bytes()).hexdigest()
        stations_hash = hashlib.sha256(stations_path.read_bytes()).hexdigest()
        with patch.multiple(
            stage1_import,
            STAGE1_DATASET_SHA256=dataset_hash,
            STAGE1_STATIONS_SHA256=stations_hash,
            STAGE1_EVENT_COUNT=501,
            STAGE1_SEQUENCE_START=1,
            STAGE1_SEQUENCE_END=501,
            STAGE1_STATION_COUNT=1,
        ):
            stage1_import.start_stage1_import(persistent_engine)
            retry_loader = OfflineLoader(persistent_engine)
            self.assertEqual(retry_loader.load_stations(stations_path), 0)
            retry_loader.load_events(events_path, load_station_ids(stations_path))
            self.assertTrue(
                stage1_import.complete_stage1_import(
                    persistent_engine, stations_path, events_path
                )
            )
            self.assertTrue(stage1_import.stage1_import_status(persistent_engine)[0])
            with persistent_engine.connect() as connection:
                self.assertEqual(
                    connection.execute(text("SELECT COUNT(*) FROM events")).scalar_one(),
                    501,
                )
                self.assertEqual(
                    connection.execute(text("SELECT COUNT(*) FROM stations")).scalar_one(),
                    1,
                )
        persistent_engine.dispose()


if __name__ == "__main__":
    unittest.main()
