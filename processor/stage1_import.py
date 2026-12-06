"""Durable completion evidence for the supplied Stage 1 dataset import."""

import hashlib
import json
from pathlib import Path

from sqlalchemy import Engine, text

from processor.dataset import (
    STAGE1_DATASET_SHA256,
    STAGE1_EVENT_COUNT,
    STAGE1_SEQUENCE_END,
    STAGE1_SEQUENCE_START,
    STAGE1_STATION_COUNT,
    STAGE1_STATIONS_SHA256,
    STAGE2_SEQUENCE_START,
)


def start_stage1_import(engine: Engine) -> None:
    """Invalidate prior completion evidence before any Stage 1 data is changed."""
    statement = (
        "INSERT INTO stage1_import_status "
        "(id, dataset_sha256, stations_sha256, expected_event_count, "
        "expected_sequence_start, expected_sequence_end, status, "
        "verified_event_count, verified_sequence_start, verified_sequence_end, "
        "started_at, completed_at) "
        "VALUES (1, :dataset_sha256, :stations_sha256, :event_count, :seq_start, "
        ":seq_end, 'loading', NULL, NULL, NULL, CURRENT_TIMESTAMP, NULL) "
        "ON DUPLICATE KEY UPDATE dataset_sha256 = VALUES(dataset_sha256), "
        "stations_sha256 = VALUES(stations_sha256), "
        "expected_event_count = VALUES(expected_event_count), "
        "expected_sequence_start = VALUES(expected_sequence_start), "
        "expected_sequence_end = VALUES(expected_sequence_end), status = 'loading', "
        "verified_event_count = NULL, verified_sequence_start = NULL, "
        "verified_sequence_end = NULL, started_at = CURRENT_TIMESTAMP, "
        "completed_at = NULL"
        if engine.dialect.name == "mysql"
        else
        "INSERT INTO stage1_import_status "
        "(id, dataset_sha256, stations_sha256, expected_event_count, "
        "expected_sequence_start, expected_sequence_end, status, "
        "verified_event_count, verified_sequence_start, verified_sequence_end, "
        "started_at, completed_at) "
        "VALUES (1, :dataset_sha256, :stations_sha256, :event_count, :seq_start, "
        ":seq_end, 'loading', NULL, NULL, NULL, CURRENT_TIMESTAMP, NULL) "
        "ON CONFLICT(id) DO UPDATE SET "
        "dataset_sha256 = excluded.dataset_sha256, "
        "stations_sha256 = excluded.stations_sha256, "
        "expected_event_count = excluded.expected_event_count, "
        "expected_sequence_start = excluded.expected_sequence_start, "
        "expected_sequence_end = excluded.expected_sequence_end, status = 'loading', "
        "verified_event_count = NULL, verified_sequence_start = NULL, "
        "verified_sequence_end = NULL, started_at = CURRENT_TIMESTAMP, "
        "completed_at = NULL"
    )
    with engine.begin() as connection:
        connection.execute(
            text(statement),
            {
                "dataset_sha256": STAGE1_DATASET_SHA256,
                "stations_sha256": STAGE1_STATIONS_SHA256,
                "event_count": STAGE1_EVENT_COUNT,
                "seq_start": STAGE1_SEQUENCE_START,
                "seq_end": STAGE1_SEQUENCE_END,
            },
        )


def complete_stage1_import(
    engine: Engine, stations_path: Path, events_path: Path
) -> bool:
    """Mark the import complete only when source identity and persisted coverage agree."""
    if _sha256_file(events_path) != STAGE1_DATASET_SHA256:
        return False
    if _sha256_file(stations_path) != STAGE1_STATIONS_SHA256:
        return False

    source_stations = json.loads(stations_path.read_text(encoding="utf-8-sig"))
    if not isinstance(source_stations, list) or len(source_stations) != STAGE1_STATION_COUNT:
        return False

    event_digest = hashlib.sha256()
    expected_stations = {
        station["station_id"]: station for station in source_stations
    }
    if len(expected_stations) != STAGE1_STATION_COUNT:
        return False

    with engine.begin() as connection:
        marker_query = "SELECT status FROM stage1_import_status WHERE id = 1"
        if engine.dialect.name == "mysql":
            marker_query += " FOR UPDATE"
        marker = connection.execute(text(marker_query)).first()
        if marker is None or marker.status != "loading":
            return False

        event_rows = connection.execute(
            text(
                "SELECT seq, payload, validation_status FROM events "
                "WHERE seq < :stage2_sequence_start ORDER BY seq"
            ),
            {"stage2_sequence_start": STAGE2_SEQUENCE_START},
        ).all()
        if len(event_rows) != STAGE1_EVENT_COUNT:
            return False
        for expected_seq, row in enumerate(event_rows, STAGE1_SEQUENCE_START):
            if row.seq != expected_seq or row.validation_status == "rejected":
                return False
            event_digest.update(row.payload.encode("utf-8"))
        if event_digest.hexdigest() != STAGE1_DATASET_SHA256:
            return False

        station_rows = connection.execute(
            text("SELECT station_id, payload FROM stations ORDER BY station_id")
        ).all()
        if len(station_rows) != STAGE1_STATION_COUNT:
            return False
        try:
            persisted_stations = {
                row.station_id: json.loads(row.payload) for row in station_rows
            }
        except (TypeError, ValueError):
            return False
        if persisted_stations != expected_stations:
            return False

        result = connection.execute(
            text(
                "UPDATE stage1_import_status SET status = 'complete', "
                "verified_event_count = :event_count, "
                "verified_sequence_start = :seq_start, "
                "verified_sequence_end = :seq_end, completed_at = CURRENT_TIMESTAMP "
                "WHERE id = 1 AND status = 'loading' "
                "AND dataset_sha256 = :dataset_sha256 "
                "AND stations_sha256 = :stations_sha256"
            ),
            {
                "event_count": STAGE1_EVENT_COUNT,
                "seq_start": STAGE1_SEQUENCE_START,
                "seq_end": STAGE1_SEQUENCE_END,
                "dataset_sha256": STAGE1_DATASET_SHA256,
                "stations_sha256": STAGE1_STATIONS_SHA256,
            },
        )
    return result.rowcount == 1


def stage1_import_status(engine: Engine) -> tuple[bool, str]:
    """Report whether the durable marker and current Stage 1 row coverage agree."""
    with engine.connect() as connection:
        marker = connection.execute(
            text(
                "SELECT dataset_sha256, stations_sha256, expected_event_count, "
                "expected_sequence_start, expected_sequence_end, status, "
                "verified_event_count, verified_sequence_start, verified_sequence_end "
                "FROM stage1_import_status WHERE id = 1"
            )
        ).first()
        if marker is None:
            return False, "no Stage 1 import marker exists"
        if marker.status != "complete":
            return False, "Stage 1 import marker is not complete"
        if (
            marker.dataset_sha256 != STAGE1_DATASET_SHA256
            or marker.stations_sha256 != STAGE1_STATIONS_SHA256
            or marker.expected_event_count != STAGE1_EVENT_COUNT
            or marker.expected_sequence_start != STAGE1_SEQUENCE_START
            or marker.expected_sequence_end != STAGE1_SEQUENCE_END
            or marker.verified_event_count != STAGE1_EVENT_COUNT
            or marker.verified_sequence_start != STAGE1_SEQUENCE_START
            or marker.verified_sequence_end != STAGE1_SEQUENCE_END
        ):
            return False, "Stage 1 completion evidence does not match the expected dataset"

        event_coverage = connection.execute(
            text(
                "SELECT COUNT(*) AS event_count, MIN(seq) AS first_seq, "
                "MAX(seq) AS last_seq FROM events WHERE seq < :stage2_sequence_start"
            ),
            {"stage2_sequence_start": STAGE2_SEQUENCE_START},
        ).first()
        station_count = connection.execute(
            text("SELECT COUNT(*) FROM stations")
        ).scalar_one()

    if (
        event_coverage.event_count != STAGE1_EVENT_COUNT
        or event_coverage.first_seq != STAGE1_SEQUENCE_START
        or event_coverage.last_seq != STAGE1_SEQUENCE_END
        or station_count != STAGE1_STATION_COUNT
    ):
        return False, "persisted Stage 1 rows no longer match the verified coverage"
    return True, "verified Stage 1 dataset and sequence coverage"


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
