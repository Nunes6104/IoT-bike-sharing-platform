"""Replay session selection for dashboard queries."""

from sqlalchemy import text
from sqlalchemy.engine import Connection

from processor.replay_session import validate_session_id


LATEST_SESSION = "latest"


def available_sessions(
    connection: Connection, session_id: str | None
) -> tuple[list[str], str | None]:
    """Return sessions (newest first) and the resolved session to filter by.

    ``session_id == "latest"`` follows the most recently created session, or
    no session filter when none exists yet.
    """
    sessions = list(connection.execute(
        text("SELECT session_id FROM replay_sessions ORDER BY created_at DESC, session_id DESC")
    ).scalars().all())
    if session_id == LATEST_SESSION:
        return sessions, sessions[0] if sessions else None
    if session_id is not None:
        validate_session_id(session_id)
        if session_id not in sessions:
            raise ValueError("replay session not found")
    return sessions, session_id


def session_filter(session_id: str | None, alias: str) -> str:
    if session_id is None:
        return "1=1"
    return (
        "EXISTS (SELECT 1 FROM replay_session_events AS r "
        f"WHERE r.seq = {alias}.seq AND r.session_id = :session_id)"
    )
