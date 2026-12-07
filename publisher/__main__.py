"""Replay the online Stage 2 event file to Mosquitto."""

import argparse
import contextlib
import logging
import os
import sys
import uuid
from pathlib import Path

from publisher.replay import (
    DEFAULT_BATCH_INTERVAL_SECONDS,
    DEFAULT_BATCH_SIZE,
    DEFAULT_CHECKPOINT,
    ReplayAlreadyRunningError,
    create_mqtt_publisher,
    remove_session_checkpoints,
    replay_file,
    replay_lock,
)
from processor.replay_session import validate_session_id


ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--data",
        type=Path,
        default=Path(os.environ.get(
            "DATA_PATH", str(ROOT / "dataset-IdC-2627" / "stage2_online.jsonl")
        )),
    )
    parser.add_argument(
        "--stations",
        type=Path,
        default=Path(os.environ.get(
            "STATIONS_PATH", str(ROOT / "dataset-IdC-2627" / "stations.json")
        )),
    )
    parser.add_argument("--group", default=os.environ.get("GROUP_NUMBER"))
    parser.add_argument(
        "--batch-size",
        type=int,
        default=int(os.environ.get("REPLAY_BATCH_SIZE", str(DEFAULT_BATCH_SIZE))),
        help="events published per batch (simulation rhythm, default 10)",
    )
    parser.add_argument(
        "--batch-interval",
        type=float,
        default=float(os.environ.get(
            "REPLAY_BATCH_INTERVAL_SECONDS", str(DEFAULT_BATCH_INTERVAL_SECONDS)
        )),
        help="wall-clock seconds between batch starts (default 2)",
    )
    parser.add_argument(
        "--checkpoint",
        type=Path,
        default=Path(os.environ.get("REPLAY_CHECKPOINT", str(DEFAULT_CHECKPOINT))),
    )
    parser.add_argument("--reset", action="store_true", help="start from line 1 and replace checkpoint")
    parser.add_argument("--session", help="canonical UUID for a separate replay session")
    parser.add_argument(
        "--new-session",
        action="store_true",
        default=os.environ.get("REPLAY_NEW_SESSION", "").strip().lower() in ("1", "true", "yes"),
        help="start a fresh session with a generated UUID from line 1 (env REPLAY_NEW_SESSION)",
    )
    parser.add_argument("--host", default=os.environ.get("MQTT_HOST", "mosquitto"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("MQTT_PORT", "1883")))
    parser.add_argument("--username", default=os.environ.get("MQTT_USERNAME", "publisher"))
    parser.add_argument(
        "--password-file",
        type=Path,
        default=Path(os.environ.get(
            "MQTT_PASSWORD_FILE", str(ROOT / ".local" / "mosquitto" / "publisher.password")
        )),
    )
    parser.add_argument(
        "--ca-cert",
        type=Path,
        default=Path(os.environ.get("MQTT_CA_CERT", str(ROOT / ".local" / "certs" / "ca.crt"))),
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    if not args.group:
        parser.error("--group or GROUP_NUMBER is required")
    if not args.data.is_file() or not args.stations.is_file():
        parser.error("event data and station reference files must exist")
    if not args.ca_cert.is_file():
        parser.error("a trusted MQTT CA certificate is required")
    if args.batch_size < 1 or not args.batch_interval > 0:
        parser.error("batch size and batch interval must be positive")
    if args.new_session:
        if args.session:
            parser.error("--session and --new-session are mutually exclusive")
        args.session = str(uuid.uuid4())
        logging.info("New replay session %s: replaying Stage 2 from line 1", args.session)

    publisher = None
    try:
        with contextlib.ExitStack() as stack:
            if args.new_session:
                # Automatic sessions also share the main stream lock, so restarts cannot
                # leave two automatic or default replays publishing at the same time.
                stack.enter_context(replay_lock(args.checkpoint))
            if args.session:
                validate_session_id(args.session)
                base_checkpoint = args.checkpoint
                args.checkpoint = args.checkpoint.with_name(
                    f"{args.checkpoint.stem}.{args.session}{args.checkpoint.suffix}"
                )
                if args.new_session:
                    removed = remove_session_checkpoints(base_checkpoint, args.session)
                    if removed:
                        logging.info("Removed %d earlier session checkpoint(s)", removed)
            password_path = Path(os.environ.get("MQTT_PASSWORD_FILE", args.password_file))
            password = password_path.read_text(encoding="utf-8").strip()
            if not password:
                raise ValueError(f"MQTT password file is empty: {args.password_file}")
            publish_and_wait, publisher = create_mqtt_publisher(
                args.host, args.port, args.username, password, args.ca_cert
            )
            count = replay_file(
                args.data,
                args.stations,
                args.group,
                args.checkpoint,
                publish_and_wait,
                batch_size=args.batch_size,
                batch_interval=args.batch_interval,
                reset=args.reset,
                session_id=args.session,
                active_snapshots=bool(args.session),
            )
        logging.info("Replay finished; acknowledged %d newly published messages", count)
        return 0
    except ReplayAlreadyRunningError as exc:
        logging.error("Replay not started: %s", exc)
        return 3
    except (OSError, ValueError, ConnectionError, TimeoutError, RuntimeError) as exc:
        logging.error("Replay failed: %s", exc)
        return 2
    finally:
        if publisher is not None:
            publisher()


if __name__ == "__main__":
    sys.exit(main())
