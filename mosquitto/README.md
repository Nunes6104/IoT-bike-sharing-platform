# Mosquitto

This folder configures Eclipse Mosquitto as the authenticated MQTT broker for the publisher and processor.

## TLS and topics

`config/mosquitto.conf` configures the listener on container port **1883** with a CA certificate, server certificate, private key, password file, and ACL. Port 1883 is TLS in this project; there is no plaintext listener. Compose publishes it on the host address selected by `MQTT_BIND` (default `127.0.0.1`, local-only) and host port `MQTT_HOST_PORT` (default `1883`). Container clients always use `mosquitto:1883`. To enable remote clients, explicitly set `MQTT_BIND=0.0.0.0` in the root `.env` and restrict access with network firewall rules. Remote clients connect to the configured host port, must validate the broker certificate with the trusted CA, use valid credentials and topic ACL permissions, and connect using a hostname or IP present in the broker certificate SAN. QoS 1 queue limits are disabled so a temporarily slower persistent processor session does not drop queued events.

Topics include the configured two-digit group:

- `idc/fcXX/status/<station_id>`
- `idc/fcXX/trips/started`
- `idc/fcXX/trips/ended`
- `idc/fcXX/trips/active` (periodic publisher snapshot for a replay session)

The publisher can write only its event topics, the processor can read them, and the health-check account is limited to its health topic. Anonymous access is disabled. Clients verify the broker certificate using `.local/certs/ca.crt`.

## Local setup

Run `python infrastructure\setup_local.py` after setting `GROUP_NUMBER` in the root `.env`. The script provisions broker credentials, ACLs, and development certificates under `.local/`; these are local secrets and must not be committed. Compose mounts the provisioned files into the container.

For an existing installation, do not rerun setup or replace credentials. Add `topic write idc/fcXX/trips/active` under `user publisher` and `topic read idc/fcXX/trips/active` under `user processor` in `.local/mosquitto/acl`, replacing `XX` with the configured group. Restart only Mosquitto with `docker compose restart mosquitto` so it copies the updated ACL; the processor reconnects. Existing data and publisher checkpoints are not reset.

Check broker status with `docker compose ps mosquitto` and `docker compose logs mosquitto`. See the root [README](../README.md) for startup and Stage 2 replay commands.
