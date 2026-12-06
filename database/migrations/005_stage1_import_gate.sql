-- Version 5: persist verified completion evidence for the Stage 1 baseline import.
CREATE TABLE IF NOT EXISTS stage1_import_status (
    id TINYINT UNSIGNED NOT NULL PRIMARY KEY,
    dataset_sha256 CHAR(64) NOT NULL,
    stations_sha256 CHAR(64) NOT NULL,
    expected_event_count INT UNSIGNED NOT NULL,
    expected_sequence_start BIGINT NOT NULL,
    expected_sequence_end BIGINT NOT NULL,
    status VARCHAR(16) NOT NULL,
    verified_event_count INT UNSIGNED NULL,
    verified_sequence_start BIGINT NULL,
    verified_sequence_end BIGINT NULL,
    started_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    completed_at TIMESTAMP NULL DEFAULT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- Existing artifacts predate the completion gate and cannot be trusted as baselines.
UPDATE ml_models SET active = 0 WHERE active = 1;
