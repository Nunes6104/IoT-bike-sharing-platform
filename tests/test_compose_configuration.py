"""Tests for Compose's MQTT host binding and broker security configuration."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which("docker"), "Docker CLI is not installed")
class ComposeSecurityConfigurationTests(unittest.TestCase):
    def test_mqtt_defaults_to_loopback_and_allows_explicit_remote_binding(self):
        with tempfile.TemporaryDirectory() as directory:
            env_file = Path(directory) / ".env"
            env_file.write_text("GROUP_NUMBER=42\n", encoding="utf-8")
            environment = os.environ.copy()
            environment.pop("GROUP_NUMBER", None)
            environment.pop("MQTT_BIND", None)
            environment.pop("MQTT_HOST_PORT", None)

            def resolved_mqtt_port():
                result = subprocess.run(
                    [
                        "docker", "compose", "--env-file", str(env_file),
                        "-f", str(ROOT / "docker-compose.yml"),
                        "config", "--format", "json",
                    ],
                    cwd=ROOT,
                    env=environment,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                config = json.loads(result.stdout)
                return config["services"]["mosquitto"]["ports"][0]

            local_port = resolved_mqtt_port()
            self.assertEqual(local_port["host_ip"], "127.0.0.1")
            self.assertEqual(local_port["target"], 1883)
            self.assertEqual(local_port["published"], "1883")

            environment["MQTT_BIND"] = "0.0.0.0"
            remote_port = resolved_mqtt_port()
            self.assertEqual(remote_port["host_ip"], "0.0.0.0")
            self.assertEqual(remote_port["target"], 1883)

            environment["MQTT_HOST_PORT"] = "28883"
            alternate_port = resolved_mqtt_port()
            self.assertEqual(alternate_port["host_ip"], "0.0.0.0")
            self.assertEqual(alternate_port["published"], "28883")

    def test_mqtt_listener_keeps_tls_authentication_and_acl(self):
        config = (ROOT / "mosquitto" / "config" / "mosquitto.conf").read_text(
            encoding="utf-8"
        )
        example_env = (ROOT / ".env.example").read_text(encoding="utf-8")
        self.assertIn("MQTT_BIND=127.0.0.1", example_env)
        for directive in (
            "protocol mqtt",
            "cafile /run/bike-certs/ca.crt",
            "certfile /run/bike-certs/server.crt",
            "keyfile /run/bike-private/server.key",
            "allow_anonymous false",
            "password_file /run/bike-private/passwords",
            "acl_file /run/bike-private/acl",
        ):
            with self.subTest(directive=directive):
                self.assertIn(directive, config)


if __name__ == "__main__":
    unittest.main()
