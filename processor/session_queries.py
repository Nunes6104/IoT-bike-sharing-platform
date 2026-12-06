"""Replay session selection for dashboard queries."""

from sqlalchemy import text
from sqlalchemy.engine import Connection

from processor.replay_session import validate_session_id


def available_sessions(connection: Connection, session_id: str | None) -> list[str]:
    sessions = connection.execute(
        text("SELECT session_id FROM replay_sessions ORDER BY session_id")
    ).scalars().all()
    if session_id is not None:
        validate_session_id(session_id)
        if session_id not in sessions:
            raise ValueError("replay session not found")
    return list(sessions)


def session_filter(session_id: str | None, alias: str) -> str:
    if session_id is None:
        return "1=1"
    return (
        "EXISTS (SELECT 1 FROM replay_session_events AS r "
        f"WHERE r.seq = {alias}.seq AND r.session_id = :session_id)"
    )
