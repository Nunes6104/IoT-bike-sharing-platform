"""Replay session identifiers and the MQTT session envelope."""

import json
from uuid import UUID


def validate_session_id(value: str) -> str:
    """Require a canonical UUID so session identifiers are safe in paths and queries."""
    try:
        parsed = UUID(value)
    except (ValueError, AttributeError, TypeError) as exc:
        raise ValueError("replay session must be a canonical UUID") from exc
    if str(parsed) != value:
        raise ValueError("replay session must be a canonical UUID")
    return value


def wrap_session_event(session_id: str, payload: bytes) -> bytes:
    """Keep the original JSONL bytes intact inside the MQTT envelope."""
    return json.dumps({
        "replay_session_id": validate_session_id(session_id),
        "payload": payload.decode("utf-8"),
    }, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
