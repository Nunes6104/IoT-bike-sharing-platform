-- Version 6: associate accepted online events with independent replay sessions.
CREATE TABLE IF NOT EXISTS replay_sessions (
    session_id CHAR(36) NOT NULL PRIMARY KEY,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS replay_session_events (
    session_id CHAR(36) NOT NULL,
    seq BIGINT NOT NULL,
    PRIMARY KEY (session_id, seq),
    FOREIGN KEY (session_id) REFERENCES replay_sessions(session_id),
    FOREIGN KEY (seq) REFERENCES online_events(seq)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
