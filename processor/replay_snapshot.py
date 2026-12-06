"""Validate and persist periodic historical active-trip snapshots."""

import json

from sqlalchemy import Engine, text

from processor.dataset import STAGE2_SEQUENCE_START
from processor.replay_session import validate_session_id
from processor.validation import parse_json_record, parse_source_timestamp, validate_event


def store_snapshot(engine: Engine, station_ids: set[str], payload: bytes) -> str:
    """Validate a snapshot and insert it once, rejecting conflicting snapshot IDs."""
    snapshot = parse_json_record(payload.decode("utf-8"))
    if set(snapshot) != {
        "snapshot_id", "replay_session_id", "through_seq", "source_timestamp", "active_trips"
    }:
        raise ValueError("invalid active-trip snapshot fields")
    snapshot_id = validate_session_id(snapshot["snapshot_id"])
    session_id = validate_session_id(snapshot["replay_session_id"])
    sequence = snapshot["through_seq"]
    if type(sequence) is not int or sequence < STAGE2_SEQUENCE_START:
        raise ValueError("snapshot sequence must identify a Stage 2 event")
    timestamp = parse_source_timestamp(snapshot["source_timestamp"])
    trips = snapshot["active_trips"]
    if not isinstance(trips, list):
        raise ValueError("active_trips must be a list")
    ride_ids: set[str] = set()
    for event in trips:
        if not isinstance(event, dict) or event.get("type") != "trip_started":
            raise ValueError("snapshot trips must be trip_started events")
        issues = validate_event(event, station_ids)
        if any(issue.severity == "error" for issue in issues):
            raise ValueError(f"invalid snapshot trip: {issues}")
        if (event["seq"] < STAGE2_SEQUENCE_START or event["seq"] > sequence
                or parse_source_timestamp(event["ts"]) > timestamp):
            raise ValueError("snapshot trip is later than its watermark")
        if event["ride_id"] in ride_ids:
            raise ValueError("duplicate ride in snapshot")
        ride_ids.add(event["ride_id"])

    canonical = json.dumps(snapshot, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    with engine.begin() as connection:
        existing = connection.execute(
            text("SELECT payload FROM replay_trip_snapshots WHERE snapshot_id = :id"),
            {"id": snapshot_id},
        ).scalar_one_or_none()
        if existing is not None:
            if existing != canonical:
                raise ValueError("snapshot identifier conflicts with an existing payload")
            return "duplicate"
        connection.execute(
            text(
                "INSERT INTO replay_trip_snapshots "
                "(snapshot_id, session_id, through_seq, source_timestamp, payload) "
                "VALUES (:id, :session, :seq, :timestamp, :payload)"
            ),
            {"id": snapshot_id, "session": session_id, "seq": sequence,
             "timestamp": snapshot["source_timestamp"], "payload": canonical},
        )
    return "stored"
