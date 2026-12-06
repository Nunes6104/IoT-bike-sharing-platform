-- Version 7: preserve periodic publisher snapshots separately from source events.
CREATE TABLE IF NOT EXISTS replay_trip_snapshots (
    snapshot_id CHAR(36) NOT NULL PRIMARY KEY,
    session_id CHAR(36) NOT NULL,
    through_seq BIGINT NOT NULL,
    source_timestamp VARCHAR(40) NOT NULL,
    received_at TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    payload LONGTEXT NOT NULL,
    INDEX idx_trip_snapshots_session_seq (session_id, through_seq, received_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
