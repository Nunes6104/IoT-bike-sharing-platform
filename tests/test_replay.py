"""Replay routing, batch pacing, checkpoint, locking, and resume tests."""

import json
import tempfile
import unittest
from datetime import datetime, timedelta
from itertools import islice
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool

from processor.analytics import AnalyticsService
from processor.event_store import EventStore
from processor.station_snapshot import StationSnapshotService
from processor.subscriber import validate_topic_event
from processor.validation import parse_json_record
from publisher.replay import (
    ReplayAlreadyRunningError,
    dataset_digest,
    event_topic,
    replay_file,
    replay_lock,
)


ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "dataset-IdC-2627"


class FakeClock:
    """Monotonic clock whose sleep advances simulated time instantly."""

    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def __call__(self):
        return self.now

    def sleep(self, delay):
        self.sleeps.append(delay)
        self.now += delay


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        station = [{
            "station_id": "JC115",
            "station_uuid": "test",
            "name": "Test Station",
            "city": "Jersey City",
            "lat": 40.7,
            "lon": -74.0,
            "capacity": 20,
        }]
        self.stations = self.root / "stations.json"
        self.stations.write_text(json.dumps(station), encoding="utf-8")
        self.data = self.root / "events.jsonl"
        self.checkpoint = self.root / "checkpoint.json"
        self.events = [
            self._event(1, "2024-03-20T00:00:00-04:00"),
            self._event(2, "2024-03-20T00:01:00-04:00"),
        ]
        self._write(self.data, self.events)

    def tearDown(self):
        self.temporary.cleanup()

    @staticmethod
    def _write(path, events):
        path.write_text("".join(json.dumps(event) + "\n" for event in events), encoding="utf-8")

    @staticmethod
    def _event(seq, timestamp):
        return {
            "type": "station_status",
            "ts": timestamp,
            "station_id": "JC115",
            "num_bikes_available": 4,
            "num_ebikes_available": 2,
            "num_bikes_disabled": 0,
            "num_docks_available": 10,
            "num_docks_disabled": 0,
            "is_installed": 1,
            "is_renting": 1,
            "is_returning": 1,
            "seq": seq,
        }

    def _events(self, count, start_seq=1):
        base = datetime.fromisoformat("2024-03-20T00:00:00-04:00")
        return [
            self._event(start_seq + index, (base + timedelta(minutes=index)).isoformat())
            for index in range(count)
        ]

    def _checkpoint(self):
        return json.loads(self.checkpoint.read_text(encoding="utf-8"))

    def test_routes_status_and_validates_topic_payload_agreement(self):
        event = self.events[0]
        topic = event_topic(event, "10")
        self.assertEqual(topic, "idc/fc10/status/JC115")
        self.assertEqual(validate_topic_event(topic, "10", event), [])
        self.assertTrue(validate_topic_event("idc/fc11/status/JC115", "10", event))
        self.assertTrue(validate_topic_event("idc/fc10/status/HB101", "10", event))

    def test_publishes_batches_of_ten_every_two_seconds_in_order_without_repeats(self):
        events = self._events(25)
        self._write(self.data, events)
        clock = FakeClock()
        published = []
        count = replay_file(
            self.data, self.stations, "10", self.checkpoint,
            lambda topic, payload: published.append((clock.now, topic, payload)),
            sleep=clock.sleep, clock=clock,
        )
        self.assertEqual(count, 25)
        times = [moment for moment, _, _ in published]
        self.assertEqual(times, [0.0] * 10 + [2.0] * 10 + [4.0] * 5)
        # Source-time gaps are one minute; pacing ignores them and never sleeps after EOF.
        self.assertEqual(clock.sleeps, [2.0, 2.0])
        self.assertEqual(
            [payload for _, _, payload in published],
            [json.dumps(event).encode() for event in events],
        )
        self.assertTrue(all(topic == "idc/fc10/status/JC115" for _, topic, _ in published))
        saved = self._checkpoint()
        self.assertEqual(saved["next_line"], 26)
        self.assertEqual(saved["last_seq"], 25)
        self.assertEqual(saved["last_timestamp"], events[-1]["ts"])

    def test_slow_acknowledgment_delays_next_batch_without_catch_up_burst(self):
        self._write(self.data, self._events(30))
        clock = FakeClock()
        starts = []

        def slow_publish(topic, payload):
            if not starts or starts[-1][1] == 10:
                starts.append([clock.now, 0])
            starts[-1][1] += 1
            if json.loads(payload)["seq"] == 10:
                clock.now += 5.0

        replay_file(self.data, self.stations, "10", self.checkpoint, slow_publish,
                    sleep=clock.sleep, clock=clock)
        self.assertEqual([start for start, _ in starts], [0.0, 5.0, 7.0])

    def test_batch_size_and_interval_are_configurable(self):
        self._write(self.data, self._events(5))
        clock = FakeClock()
        published = []
        replay_file(self.data, self.stations, "10", self.checkpoint,
                    lambda topic, payload: published.append(clock.now),
                    batch_size=2, batch_interval=0.5, sleep=clock.sleep, clock=clock)
        self.assertEqual(published, [0.0, 0.0, 0.5, 0.5, 1.0])

    def test_invalid_pacing_is_rejected(self):
        for options in ({"batch_size": 0}, {"batch_size": True}, {"batch_interval": 0},
                        {"batch_interval": -2}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                replay_file(self.data, self.stations, "10", self.checkpoint,
                            lambda topic, payload: None, **options)

    def test_failure_mid_batch_checkpoints_only_acknowledged_batches_and_resumes(self):
        events = self._events(25)
        self._write(self.data, events)
        attempts = []

        def fail_in_second_batch(topic, payload):
            attempts.append(payload)
            if len(attempts) == 15:
                raise ConnectionError("simulated broker disconnect")

        with self.assertRaises(ConnectionError):
            replay_file(self.data, self.stations, "10", self.checkpoint, fail_in_second_batch,
                        sleep=lambda delay: None, clock=lambda: 0.0)
        self.assertEqual(self._checkpoint()["next_line"], 11)

        resumed = []
        count = replay_file(self.data, self.stations, "10", self.checkpoint,
                            lambda topic, payload: resumed.append(payload),
                            sleep=lambda delay: None, clock=lambda: 0.0)
        self.assertEqual(count, 15)
        self.assertEqual(resumed, [json.dumps(event).encode() for event in events[10:]])

    def test_failed_qos_ack_leaves_batch_uncheckpointed(self):
        class PublishReceipt:
            def __init__(self, fail=False):
                self.fail = fail

            def wait_for_publish(self, timeout):
                if self.fail:
                    raise TimeoutError("simulated QoS acknowledgment timeout")

            def is_published(self):
                return not self.fail

        self._write(self.data, self._events(15))
        calls = 0

        def publish(topic, payload):
            nonlocal calls
            calls += 1
            return PublishReceipt(fail=calls == 12)

        with self.assertRaises(TimeoutError):
            replay_file(self.data, self.stations, "10", self.checkpoint, publish,
                        sleep=lambda delay: None, clock=lambda: 0.0)
        self.assertEqual(self._checkpoint()["next_line"], 11)

    def test_unpublished_receipt_is_not_checkpointed(self):
        class NeverAcknowledged:
            def wait_for_publish(self, timeout):
                return None

            def is_published(self):
                return False

        with self.assertRaises(TimeoutError):
            replay_file(self.data, self.stations, "10", self.checkpoint,
                        lambda topic, payload: NeverAcknowledged(),
                        sleep=lambda delay: None, clock=lambda: 0.0)
        self.assertFalse(self.checkpoint.exists())

    def test_invalid_record_stops_before_publishing_its_batch(self):
        lines = [json.dumps(event) for event in self._events(11)] + ["{not json"]
        self.data.write_text("\n".join(lines) + "\n", encoding="utf-8")
        published = []
        with self.assertRaises(ValueError):
            replay_file(self.data, self.stations, "10", self.checkpoint,
                        lambda topic, payload: published.append(payload),
                        sleep=lambda delay: None, clock=lambda: 0.0)
        self.assertEqual(len(published), 10)
        self.assertEqual(self._checkpoint()["next_line"], 11)

    def test_backwards_source_timestamp_is_rejected(self):
        self._write(self.data, [self.events[1], self.events[0]])
        with self.assertRaises(ValueError):
            replay_file(self.data, self.stations, "10", self.checkpoint,
                        lambda topic, payload: None,
                        sleep=lambda delay: None, clock=lambda: 0.0)

    def test_completed_replay_ends_and_is_not_restarted_automatically(self):
        replay_file(self.data, self.stations, "10", self.checkpoint,
                    lambda topic, payload: None, sleep=lambda delay: None, clock=lambda: 0.0)
        published = []
        count = replay_file(self.data, self.stations, "10", self.checkpoint,
                            lambda topic, payload: published.append(payload),
                            sleep=lambda delay: None, clock=lambda: 0.0)
        self.assertEqual(count, 0)
        self.assertEqual(published, [])
        count = replay_file(self.data, self.stations, "10", self.checkpoint,
                            lambda topic, payload: published.append(payload),
                            reset=True, sleep=lambda delay: None, clock=lambda: 0.0)
        self.assertEqual(count, 2)

    def test_resume_rejects_changed_dataset_or_group(self):
        replay_file(self.data, self.stations, "10", self.checkpoint,
                    lambda topic, payload: None, sleep=lambda delay: None, clock=lambda: 0.0)
        with self.assertRaises(ValueError):
            replay_file(self.data, self.stations, "11", self.checkpoint,
                        lambda topic, payload: None)
        self._write(self.data, self.events[:1])
        with self.assertRaises(ValueError):
            replay_file(self.data, self.stations, "10", self.checkpoint,
                        lambda topic, payload: None)

    def test_timestamp_paced_v1_checkpoint_is_migrated_without_losing_position(self):
        self.checkpoint.write_text(json.dumps({
            "version": 1, "dataset_sha256": dataset_digest(self.data),
            "group_number": "10", "speed": 60, "next_line": 2,
            "last_timestamp": self.events[0]["ts"], "session_id": None,
        }), encoding="utf-8")
        published = []
        count = replay_file(self.data, self.stations, "10", self.checkpoint,
                            lambda topic, payload: published.append(payload),
                            sleep=lambda delay: None, clock=lambda: 0.0)
        self.assertEqual(count, 1)
        self.assertEqual(published, [json.dumps(self.events[1]).encode()])
        saved = self._checkpoint()
        self.assertEqual(saved["version"], 2)
        self.assertNotIn("speed", saved)

    def test_second_instance_cannot_replay_the_same_stream_concurrently(self):
        published = []
        with replay_lock(self.checkpoint):
            with self.assertRaises(ReplayAlreadyRunningError):
                replay_file(self.data, self.stations, "10", self.checkpoint,
                            lambda topic, payload: published.append(payload),
                            reset=True, sleep=lambda delay: None, clock=lambda: 0.0)
        self.assertEqual(published, [])
        self.assertFalse(self.checkpoint.exists())
        count = replay_file(self.data, self.stations, "10", self.checkpoint,
                            lambda topic, payload: published.append(payload),
                            sleep=lambda delay: None, clock=lambda: 0.0)
        self.assertEqual(count, 2)

    def test_session_envelope_preserves_payload_and_checkpoint_identity(self):
        session_id = "11111111-1111-4111-8111-111111111111"
        published = []
        replay_file(
            self.data, self.stations, "10", self.checkpoint,
            lambda topic, payload: published.append(payload),
            session_id=session_id, sleep=lambda delay: None, clock=lambda: 0.0,
        )
        envelope = json.loads(published[0])
        self.assertEqual(envelope["replay_session_id"], session_id)
        self.assertEqual(envelope["payload"].encode(), json.dumps(self.events[0]).encode())
        with self.assertRaises(ValueError):
            replay_file(
                self.data, self.stations, "10", self.checkpoint,
                lambda topic, payload: None,
                session_id="22222222-2222-4222-8222-222222222222",
            )

    def test_snapshots_follow_acknowledged_batches_and_resume_preserves_active_trips(self):
        start = {
            "type": "trip_started", "seq": 53725, "ts": "2024-03-20T00:00:00-04:00",
            "ride_id": "ride", "rideable_type": "classic_bike", "member_casual": "member",
            "start_station_id": "JC115", "start_lat": 40.7, "start_lng": -74.0,
        }
        end = {
            **start, "type": "trip_ended", "seq": 53726, "ts": "2024-03-20T00:00:05-04:00",
            "started_at": start["ts"], "ended_at": "2024-03-20T00:00:05-04:00",
            "duration_s": 5, "end_station_id": "JC115", "end_lat": 40.7, "end_lng": -74.0,
        }
        self._write(self.data, [start, end])
        clock = FakeClock()
        published = []

        def fail_end(topic, payload):
            if topic.endswith("/ended"):
                raise ConnectionError("interrupted")
            published.append((clock.now, topic, json.loads(payload)))

        session = "11111111-1111-4111-8111-111111111111"
        with self.assertRaises(ConnectionError):
            replay_file(self.data, self.stations, "10", self.checkpoint, fail_end,
                        batch_size=1, session_id=session, active_snapshots=True,
                        sleep=clock.sleep, clock=clock)
        snapshots = [item for item in published if item[1].endswith("/active")]
        self.assertEqual([item[0] for item in snapshots], [0.0])
        self.assertEqual(snapshots[0][2]["active_trips"], [start])
        self.assertEqual(self._checkpoint()["next_line"], 2)

        published.clear()
        replay_file(self.data, self.stations, "10", self.checkpoint,
                    lambda topic, payload: published.append((clock.now, topic, json.loads(payload))),
                    batch_size=1, session_id=session, active_snapshots=True,
                    sleep=clock.sleep, clock=clock)
        snapshots = [item for item in published if item[1].endswith("/active")]
        self.assertEqual([item[2]["active_trips"] for item in snapshots], [[]])
        self.assertEqual(snapshots[-1][2]["through_seq"], 53726)

    def test_completed_checkpoint_republishes_snapshot_after_snapshot_failure(self):
        event = self._event(53725, "2024-03-20T00:00:00-04:00")
        self._write(self.data, [event])
        session = "11111111-1111-4111-8111-111111111111"

        def fail_snapshot(topic, payload):
            if topic.endswith("/active"):
                raise ConnectionError("snapshot delivery failed")

        with self.assertRaises(ConnectionError):
            replay_file(self.data, self.stations, "10", self.checkpoint, fail_snapshot,
                        session_id=session, active_snapshots=True)
        published = []
        count = replay_file(
            self.data, self.stations, "10", self.checkpoint,
            lambda topic, payload: published.append((topic, json.loads(payload))),
            session_id=session, active_snapshots=True,
        )
        self.assertEqual(count, 0)
        self.assertEqual(len(published), 1)
        self.assertTrue(published[0][0].endswith("/active"))
        self.assertEqual(published[0][1]["through_seq"], 53725)


class PublisherStartupTests(unittest.TestCase):
    """Each publisher start in demo mode is a fresh session from line 1."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        root = Path(self.temporary.name)
        (root / "ca.crt").write_text("test", encoding="utf-8")
        (root / "password").write_text("secret", encoding="utf-8")
        self.checkpoint = root / "state" / "stage2.checkpoint.json"
        self.env = {
            "GROUP_NUMBER": "19",
            "DATA_PATH": str(DATASET / "stage2_online.jsonl"),
            "STATIONS_PATH": str(DATASET / "stations.json"),
            "MQTT_CA_CERT": str(root / "ca.crt"),
            "MQTT_PASSWORD_FILE": str(root / "password"),
            "REPLAY_CHECKPOINT": str(self.checkpoint),
            "REPLAY_NEW_SESSION": "true",
        }

    def tearDown(self):
        self.temporary.cleanup()

    def run_main(self):
        from unittest import mock
        import publisher.__main__ as cli

        with mock.patch.dict("os.environ", self.env), \
                mock.patch("sys.argv", ["publisher"]), \
                mock.patch.object(cli, "create_mqtt_publisher", return_value=(lambda t, p: None, lambda: None)) as connect, \
                mock.patch.object(cli, "replay_file", return_value=0) as replay:
            code = cli.main()
        return code, connect, replay

    def test_each_start_uses_a_new_session_and_its_own_checkpoint(self):
        sessions = []
        for _ in range(2):
            code, _, replay = self.run_main()
            self.assertEqual(code, 0)
            args, kwargs = replay.call_args
            session = kwargs["session_id"]
            self.assertEqual(args[3].name, f"stage2.checkpoint.{session}.json")
            self.assertFalse(kwargs["reset"])
            self.assertTrue(kwargs["active_snapshots"])
            sessions.append(session)
        self.assertNotEqual(sessions[0], sessions[1])

    def test_automatic_session_refuses_while_another_replay_holds_the_stream(self):
        with replay_lock(self.checkpoint):
            code, connect, replay = self.run_main()
        self.assertEqual(code, 3)
        connect.assert_not_called()
        replay.assert_not_called()

    def test_new_session_removes_idle_earlier_session_checkpoints_only(self):
        state = self.checkpoint.parent
        state.mkdir(parents=True)
        old = state / "stage2.checkpoint.11111111-1111-4111-8111-111111111111.json"
        busy = state / "stage2.checkpoint.22222222-2222-4222-8222-222222222222.json"
        for path in (old, busy, self.checkpoint):
            path.write_text("{}", encoding="utf-8")
        with replay_lock(busy):
            code, _, _ = self.run_main()
        self.assertEqual(code, 0)
        self.assertFalse(old.exists())
        self.assertTrue(busy.exists())
        self.assertTrue(self.checkpoint.exists())


class ReplayToDashboardTests(unittest.TestCase):
    """Online views read only what the processor has persisted, never the publisher."""

    RANGE = ("2024-03-13T00:00:00-04:00", "2024-03-23T00:00:00-04:00")

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.data = self.root / "stage2_prefix.jsonl"
        with (DATASET / "stage2_online.jsonl").open("rb") as source:
            self.data.write_bytes(b"".join(islice(source, 25)))
        self.engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
        )
        event_columns = """
            seq INTEGER PRIMARY KEY, type TEXT NOT NULL, ts_utc DATETIME NOT NULL,
            payload TEXT NOT NULL, validation_status TEXT NOT NULL,
            validation_reason TEXT, source_line_number INTEGER
        """
        stations = json.loads((DATASET / "stations.json").read_text(encoding="utf-8"))
        with self.engine.begin() as connection:
            connection.execute(text(f"CREATE TABLE events ({event_columns})"))
            connection.execute(text(f"CREATE TABLE online_events ({event_columns})"))
            connection.execute(text(
                "CREATE TABLE stations (station_id TEXT PRIMARY KEY, payload TEXT NOT NULL)"
            ))
            connection.execute(text("CREATE TABLE replay_sessions (session_id TEXT PRIMARY KEY, created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP)"))
            connection.execute(text(
                "CREATE TABLE replay_session_events (session_id TEXT NOT NULL, "
                "seq INTEGER NOT NULL, PRIMARY KEY (session_id, seq))"
            ))
            connection.execute(text(
                "CREATE TABLE event_conflicts (seq INTEGER NOT NULL, old_hash TEXT, "
                "new_hash TEXT NOT NULL, old_payload TEXT, new_payload TEXT, "
                "UNIQUE(seq, new_hash))"
            ))
            connection.execute(text(
                "CREATE TABLE rejected_messages (source TEXT NOT NULL, topic TEXT NOT NULL, "
                "payload_hash TEXT NOT NULL, raw_payload_base64 TEXT NOT NULL, "
                "issues TEXT NOT NULL, PRIMARY KEY(source, topic, payload_hash))"
            ))
            for station in stations:
                connection.execute(
                    text("INSERT INTO stations (station_id, payload) VALUES (:id, :payload)"),
                    {"id": station["station_id"], "payload": json.dumps(station)},
                )
        self.store = EventStore(self.engine, {station["station_id"] for station in stations})
        self.analytics = AnalyticsService(self.engine)
        self.map = StationSnapshotService(self.engine)

    def tearDown(self):
        self.engine.dispose()
        self.temporary.cleanup()

    def _process(self, messages):
        for topic, payload in messages:
            event = parse_json_record(payload.decode("utf-8"))
            self.assertEqual(validate_topic_event(topic, "10", event), [])
            self.assertIn(
                self.store.ingest(payload, source="mqtt", topic=topic),
                ("stored", "warning", "duplicate"),
            )

    def _views(self):
        streams = self.analytics.summarize(*self.RANGE, "day")["streams"]
        reported = {
            station["station_id"] for station in self.map.latest()["stations"]
            if station["status"] is not None
        }
        return streams, reported

    def test_views_show_only_events_persisted_after_broker_acknowledgment(self):
        source = [
            parse_json_record(line)
            for line in self.data.read_text(encoding="utf-8").splitlines()
        ]
        broker_queue = []
        clock = FakeClock()
        replay_file(self.data, DATASET / "stations.json", "10", self.root / "checkpoint.json",
                    lambda topic, payload: broker_queue.append((topic, payload)),
                    sleep=clock.sleep, clock=clock)
        self.assertEqual(len(broker_queue), 25)

        # Broker-acknowledged but not yet persisted messages are invisible.
        streams, reported = self._views()
        self.assertEqual(streams["online_events"], 0)
        self.assertEqual(reported, set())

        self._process(broker_queue[:10])
        streams, reported = self._views()
        self.assertEqual(streams["online_events"], 10)
        self.assertEqual(streams["latest_online_seq"], source[9]["seq"])
        self.assertEqual(streams["latest_online_timestamp"], source[9]["ts"])
        self.assertEqual(reported, {
            event["station_id"] for event in source[:10] if event["type"] == "station_status"
        })

        # Redelivery of the first batch is idempotent.
        self._process(broker_queue[10:] + broker_queue[:10])
        streams, reported = self._views()
        self.assertEqual(streams["online_events"], 25)
        self.assertEqual(streams["latest_online_seq"], source[-1]["seq"])
        self.assertEqual(reported, {
            event["station_id"] for event in source if event["type"] == "station_status"
        })


if __name__ == "__main__":
    unittest.main()
