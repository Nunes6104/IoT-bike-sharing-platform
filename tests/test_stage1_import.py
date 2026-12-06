"""Tests for durable Stage 1 completion evidence and restart-safe gating."""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import create_engine, text

import processor.stage1_import as stage1_import


class Stage1ImportGateTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.root = Path(self.tempdir.name)
        self.stations_path = self.root / "stations.json"
        self.events_path = self.root / "stage1.jsonl"
        self.stations = [{
            "station_id": "JC115",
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


if __name__ == "__main__":
    unittest.main()
