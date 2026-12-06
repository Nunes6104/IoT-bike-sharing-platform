"""Dataset-backed SQLite integration test for the offline loader."""

import io
import unittest
from contextlib import redirect_stderr
from pathlib import Path

from sqlalchemy import create_engine, text

from processor.offline_loader import OfflineLoader
from processor.validation import load_station_ids


class DatasetLoaderTests(unittest.TestCase):
    def test_dataset_loads_into_sqlite(self):
        """Load the supplied Stage 1 dataset and verify persisted counts."""
        root = Path(__file__).resolve().parents[1]
        stations_path = root / "dataset-IdC-2627" / "stations.json"
        events_path = root / "dataset-IdC-2627" / "stage1_offline.jsonl"
        engine = create_engine("sqlite:///:memory:", echo=False)
        self.addCleanup(engine.dispose)

        with engine.begin() as conn:
            conn.execute(text("""
                CREATE TABLE IF NOT EXISTS stations (
                    station_id TEXT PRIMARY KEY,
                    payload TEXT NOT NULL
                )
            """))
            conn.execute(text("""
                CREATE TABLE IF NOT EXISTS stage1_import_status (
                    id INTEGER PRIMARY KEY,
                    status TEXT NOT NULL,
                    verified_event_count INTEGER,
                    verified_sequence_start INTEGER,
                    verified_sequence_end INTEGER,
                    completed_at TIMESTAMP
                )
            """))
            conn.execute(text("""
                CREATE TABLE IF NOT EXISTS events (
                    seq INTEGER PRIMARY KEY,
                    type TEXT NOT NULL,
                    ts_utc DATETIME NOT NULL,
                    payload TEXT NOT NULL,
                    validation_status TEXT NOT NULL DEFAULT 'valid',
                    validation_reason TEXT,
                    source_line_number INTEGER
                )
            """))
            conn.execute(text("""
                CREATE TABLE IF NOT EXISTS rejected_lines (
                    source_path TEXT NOT NULL,
                    line_number INTEGER NOT NULL,
                    raw_text TEXT NOT NULL,
                    issues TEXT NOT NULL,
                    PRIMARY KEY (source_path, line_number)
                )
            """))

        station_ids = load_station_ids(stations_path)
        self.assertEqual(len(station_ids), 83)

        loader = OfflineLoader(engine, dry_run=True)
        self.assertEqual(loader.load_stations(stations_path), 0)
        self.assertEqual(loader.stats["stations_loaded"], 83)

        loader = OfflineLoader(engine, dry_run=False)
        loader.load_events(events_path, station_ids)
        with redirect_stderr(io.StringIO()):
            exit_code = loader.report()

        with engine.connect() as conn:
            events_count = conn.execute(text("SELECT COUNT(*) FROM events")).scalar_one()
            warnings_count = conn.execute(
                text("SELECT COUNT(*) FROM events WHERE validation_status = 'warning'")
            ).scalar_one()
            rejected_count = conn.execute(
                text("SELECT COUNT(*) FROM rejected_lines")
            ).scalar_one()

        self.assertEqual(loader.stats["records_read"], 53724)
        self.assertEqual(loader.stats["records_processed"], 53724)
        self.assertEqual(warnings_count, loader.stats["records_with_warnings"])
        self.assertEqual(rejected_count, 0)
        self.assertEqual(loader.stats["errors"], 0)
        self.assertEqual(events_count, loader.stats["records_processed"])
        self.assertEqual(exit_code, 0)
