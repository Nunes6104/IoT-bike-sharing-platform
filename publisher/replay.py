"""Replay Stage 2 JSONL events over verified MQTT/TLS in fixed-size, fixed-rate batches.

Source timestamps and payloads are published unchanged; they remain the historical
event time. The wall-clock publication rhythm is a simulation setting only.
"""

import hashlib
import json
import logging
import os
import ssl
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import BinaryIO, Callable, Iterator
from uuid import uuid4

from processor.validation import load_station_ids, parse_json_record, parse_source_timestamp, validate_event
from processor.replay_session import validate_session_id, wrap_session_event


LOGGER = logging.getLogger("publisher.replay")
DEFAULT_CHECKPOINT = Path(".local/publisher/stage2.checkpoint.json")
DEFAULT_BATCH_SIZE = 10
DEFAULT_BATCH_INTERVAL_SECONDS = 2.0
CHECKPOINT_VERSION = 2
ACK_TIMEOUT_SECONDS = 60
RECONNECT_TIMEOUT_SECONDS = 60


class ReplayAlreadyRunningError(RuntimeError):
    """Another process holds the replay lock for the same checkpoint."""


def event_topic(event: dict, group_number: str) -> str:
    """Map a validated event to its single group-specific MQTT topic."""
    prefix = f"idc/fc{group_number}"
    if event.get("type") == "station_status":
        return f"{prefix}/status/{event['station_id']}"
    if event.get("type") == "trip_started":
        return f"{prefix}/trips/started"
    if event.get("type") == "trip_ended":
        return f"{prefix}/trips/ended"
    raise ValueError(f"unsupported event type: {event.get('type')!r}")


def dataset_digest(path: Path) -> str:
    """Hash a file in bounded memory for checkpoint identity."""
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def count_lines(path: Path) -> int:
    """Count JSONL records for progress reporting."""
    with path.open("rb") as source:
        return sum(1 for _ in source)


def _lock_file(handle: BinaryIO, lock: bool) -> None:
    if os.name == "nt":
        import msvcrt

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK if lock else msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle.fileno(), (fcntl.LOCK_EX | fcntl.LOCK_NB) if lock else fcntl.LOCK_UN)


@contextmanager
def replay_lock(checkpoint_path: Path) -> Iterator[None]:
    """Hold an OS-level exclusive lock so one process at a time replays a checkpointed stream.

    The operating system releases the lock when the process exits, so a crash cannot
    leave a stale lock. Containers sharing the checkpoint volume on one host share it.
    """
    lock_path = checkpoint_path.with_name(checkpoint_path.name + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+b") as handle:
        try:
            _lock_file(handle, True)
        except OSError as exc:
            raise ReplayAlreadyRunningError(
                f"another publisher is already replaying with checkpoint {checkpoint_path}"
            ) from exc
        try:
            yield
        finally:
            _lock_file(handle, False)


def remove_session_checkpoints(base_checkpoint: Path, keep_session: str) -> int:
    """Delete checkpoints of earlier sessions that are not currently replaying.

    Sessions still held by a running publisher are skipped, so this never interrupts them.
    """
    removed = 0
    pattern = f"{base_checkpoint.stem}.*{base_checkpoint.suffix}"
    for path in base_checkpoint.parent.glob(pattern):
        session = path.name[len(base_checkpoint.stem) + 1:-len(base_checkpoint.suffix) or None]
        try:
            validate_session_id(session)
        except ValueError:
            continue
        if session == keep_session:
            continue
        try:
            with replay_lock(path):
                path.unlink(missing_ok=True)
        except ReplayAlreadyRunningError:
            continue
        path.with_name(path.name + ".lock").unlink(missing_ok=True)
        removed += 1
    return removed


def load_checkpoint(
    path: Path,
    file_digest: str,
    group_number: str,
    reset: bool = False,
    session_id: str | None = None,
) -> dict:
    """Load a compatible replay checkpoint or initialize an empty one.

    Version 1 checkpoints from the former timestamp-paced publisher are migrated:
    their acknowledged position stays valid because pacing does not alter the stream.
    """
    if reset and path.exists():
        path.unlink()
    if not path.exists():
        return {
            "version": CHECKPOINT_VERSION,
            "dataset_sha256": file_digest,
            "group_number": group_number,
            "next_line": 1,
            "last_timestamp": None,
            "last_seq": None,
            "session_id": session_id,
        }
    checkpoint = json.loads(path.read_text(encoding="utf-8"))
    if checkpoint.get("version") == 1:
        checkpoint.pop("speed", None)
        checkpoint.setdefault("last_seq", None)
        checkpoint["version"] = CHECKPOINT_VERSION
    expected = {
        "version": CHECKPOINT_VERSION,
        "dataset_sha256": file_digest,
        "group_number": group_number,
        "session_id": session_id,
    }
    if any(checkpoint.get(key) != value for key, value in expected.items()):
        raise ValueError("checkpoint belongs to a different dataset or replay configuration")
    if not isinstance(checkpoint.get("next_line"), int) or checkpoint["next_line"] < 1:
        raise ValueError("checkpoint next_line is invalid")
    return checkpoint


def save_checkpoint(path: Path, checkpoint: dict) -> None:
    """Atomically persist the next line only after its broker acknowledgment."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as destination:
        json.dump(checkpoint, destination, sort_keys=True)
        destination.write("\n")
        destination.flush()
        os.fsync(destination.fileno())
    try:
        temporary.chmod(0o600)
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def _wait_for_ack(receipt: object | None) -> None:
    """Wait for a broker acknowledgment when the publisher returns one."""
    if receipt is None:
        return
    wait = getattr(receipt, "wait_for_publish", None)
    is_published = getattr(receipt, "is_published", None)
    if not callable(wait) or not callable(is_published):
        raise TypeError("publish callback must return None or an MQTT publish receipt")
    wait(timeout=ACK_TIMEOUT_SECONDS)
    if not is_published():
        raise TimeoutError("MQTT QoS 1 acknowledgment timed out")


def _read_batches(
    source: BinaryIO,
    first_line: int,
    batch_size: int,
    on_skipped: Callable[[bytes], None] | None,
) -> Iterator[list[tuple[int, bytes]]]:
    batch: list[tuple[int, bytes]] = []
    for line_number, raw_line in enumerate(source, 1):
        if line_number < first_line:
            if on_skipped is not None:
                on_skipped(raw_line)
            continue
        batch.append((line_number, raw_line.rstrip(b"\r\n")))
        if len(batch) == batch_size:
            yield batch
            batch = []
    if batch:
        yield batch


def replay_file(
    path: Path,
    stations_path: Path,
    group_number: str,
    checkpoint_path: Path,
    publish_and_wait: Callable[[str, bytes], object | None],
    *,
    batch_size: int = DEFAULT_BATCH_SIZE,
    batch_interval: float = DEFAULT_BATCH_INTERVAL_SECONDS,
    reset: bool = False,
    session_id: str | None = None,
    active_snapshots: bool = False,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> int:
    """Publish the file in order, ``batch_size`` events every ``batch_interval`` seconds.

    Batches start ``batch_interval`` seconds apart (start to start). A slow broker
    delays the next batch instead of causing a catch-up burst. Each batch is validated
    before any of it is published, and the checkpoint advances only after every event
    in the batch has a QoS 1 broker acknowledgment. The replay stops at end of file;
    a completed checkpoint is never restarted automatically.
    """
    if len(group_number) != 2 or not group_number.isdigit():
        raise ValueError("group number must contain exactly two digits")
    if isinstance(batch_size, bool) or not isinstance(batch_size, int) or batch_size < 1:
        raise ValueError("batch size must be a positive integer")
    if not batch_interval > 0:
        raise ValueError("batch interval must be positive")
    if session_id is not None:
        validate_session_id(session_id)
    if active_snapshots and session_id is None:
        raise ValueError("active-trip snapshots require a replay session")
    station_ids = load_station_ids(stations_path)
    file_digest = dataset_digest(path)
    total_lines = count_lines(path)

    with replay_lock(checkpoint_path):
        checkpoint = load_checkpoint(
            checkpoint_path, file_digest, group_number, reset, session_id
        )
        previous_timestamp = (
            parse_source_timestamp(checkpoint["last_timestamp"])
            if checkpoint["last_timestamp"] else None
        )
        published = 0
        active_trips: dict[str, dict] = {}
        through: dict[str, object] = {"seq": None, "ts": None}

        def update_active(event: dict) -> None:
            through.update(seq=event["seq"], ts=event["ts"])
            if event["type"] == "trip_started":
                active_trips[event["ride_id"]] = event
            elif event["type"] == "trip_ended":
                active_trips.pop(event["ride_id"], None)

        def publish_snapshot() -> None:
            if through["seq"] is None:
                return
            payload = json.dumps({
                "snapshot_id": str(uuid4()),
                "replay_session_id": session_id,
                "through_seq": through["seq"],
                "source_timestamp": through["ts"],
                "active_trips": sorted(active_trips.values(), key=lambda event: event["seq"]),
            }, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
            _wait_for_ack(publish_and_wait(f"idc/fc{group_number}/trips/active", payload))

        skipped = (
            (lambda raw: update_active(parse_json_record(raw.decode("utf-8"))))
            if active_snapshots else None
        )
        LOGGER.info(
            "Replay starting at line %d of %d: %d events per batch every %g s "
            "(simulation rhythm; source timestamps are unchanged)",
            checkpoint["next_line"], total_lines, batch_size, batch_interval,
        )
        next_batch_at: float | None = None
        with path.open("rb") as source:
            for batch in _read_batches(source, checkpoint["next_line"], batch_size, skipped):
                prepared: list[tuple[int, datetime, dict, bytes]] = []
                for line_number, payload in batch:
                    try:
                        event = parse_json_record(payload.decode("utf-8"))
                    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
                        raise ValueError(f"invalid JSON at line {line_number}: {exc}") from exc
                    issues = validate_event(event, station_ids)
                    if any(issue.severity == "error" for issue in issues):
                        raise ValueError(f"invalid event at line {line_number}: {issues}")
                    timestamp = parse_source_timestamp(event["ts"])
                    if previous_timestamp is not None and timestamp < previous_timestamp:
                        raise ValueError(
                            f"source timestamp moved backwards at line {line_number}"
                        )
                    previous_timestamp = timestamp
                    prepared.append((line_number, timestamp, event, payload))

                if next_batch_at is not None:
                    delay = next_batch_at - clock()
                    if delay > 0:
                        sleep(delay)
                batch_started = clock()
                receipts = [
                    publish_and_wait(
                        event_topic(event, group_number),
                        wrap_session_event(session_id, payload) if session_id else payload,
                    )
                    for _, _, event, payload in prepared
                ]
                for receipt in receipts:
                    _wait_for_ack(receipt)

                last_line, last_timestamp, last_event, _ = prepared[-1]
                checkpoint.update({
                    "next_line": last_line + 1,
                    "last_timestamp": last_timestamp.isoformat(),
                    "last_seq": last_event["seq"],
                })
                save_checkpoint(checkpoint_path, checkpoint)
                published += len(prepared)
                LOGGER.info(
                    "Batch acknowledged by broker: lines %d-%d of %d, seq %s-%s, source time %s",
                    prepared[0][0], last_line, total_lines,
                    prepared[0][2]["seq"], last_event["seq"], last_event["ts"],
                )
                if active_snapshots:
                    for _, _, event, _ in prepared:
                        update_active(event)
                    publish_snapshot()
                next_batch_at = batch_started + batch_interval
        if active_snapshots and published == 0:
            publish_snapshot()
        LOGGER.info("End of file reached; the replay does not restart automatically")
    return published


def create_mqtt_publisher(
    host: str,
    port: int,
    username: str,
    password: str,
    ca_file: Path,
) -> tuple[Callable[[str, bytes], object], Callable[[], None]]:
    """Connect Paho with CA and hostname verification and return publish/close calls."""
    import paho.mqtt.client as mqtt

    connected = threading.Event()
    connection_error: list[str] = []
    client = mqtt.Client(
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        # Unique per process: containers can share a PID, and a reused client ID
        # would make the broker disconnect the other publisher.
        client_id=f"bike-publisher-{uuid4().hex[:12]}",
        protocol=mqtt.MQTTv311,
        clean_session=True,
    )
    client.username_pw_set(username, password)
    context = ssl.create_default_context(cafile=str(ca_file))
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.verify_mode = ssl.CERT_REQUIRED
    context.check_hostname = True
    client.tls_set_context(context)
    client.reconnect_delay_set(min_delay=1, max_delay=30)

    def on_connect(client_instance, userdata, flags, reason_code, properties):
        if reason_code == 0:
            connected.set()
        else:
            connection_error.append(str(reason_code))

    def on_connect_fail(client_instance, userdata):
        LOGGER.warning("MQTT connection attempt failed")

    def on_disconnect(client_instance, userdata, disconnect_flags, reason_code, properties):
        connected.clear()
        if reason_code != 0:
            LOGGER.warning("MQTT disconnected (%s); waiting for automatic reconnection", reason_code)

    client.on_connect = on_connect
    client.on_connect_fail = on_connect_fail
    client.on_disconnect = on_disconnect
    client.connect_async(host, port, keepalive=60)
    client.loop_start()
    if not connected.wait(timeout=RECONNECT_TIMEOUT_SECONDS):
        client.loop_stop()
        client.disconnect()
        detail = connection_error[-1] if connection_error else "connection timed out"
        raise ConnectionError(f"cannot connect to MQTT broker: {detail}")

    def publish(topic: str, payload: bytes):
        if not connected.wait(timeout=RECONNECT_TIMEOUT_SECONDS):
            raise ConnectionError("MQTT broker connection was not restored")
        result = client.publish(topic, payload, qos=1, retain=False)
        if result.rc != mqtt.MQTT_ERR_SUCCESS:
            raise ConnectionError(f"MQTT publish failed for {topic}: {result.rc}")
        return result

    def close() -> None:
        client.disconnect()
        client.loop_stop()

    return publish, close
