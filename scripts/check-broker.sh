#!/usr/bin/env bash
# Check, against the real broker, that it asks for a user and applies the ACL.
# Run by CI. It starts the broker if needed and leaves it running.
set -euo pipefail

cd "$(dirname "$0")/.."

docker compose up -d --wait mosquitto

# Runs in the broker container, which has the clients and the passwords.
docker compose exec -T mosquitto sh -eu <<'CHECK'
topic=greenhouse/actuators/commands
heard=$(mktemp)
trap 'rm -f "$heard"' EXIT

if mosquitto_pub -t "$topic" -m anonymous 2>/dev/null; then
    echo "FAIL: the broker accepts clients without a user" >&2
    exit 1
fi

# The ACL denies in silence, so listen to what really gets through: the
# message of the monitor must not, the one of the executor must.
mosquitto_sub -u operator -P "$MQTT_OPERATOR_PASSWORD" -t "$topic" -C 1 -W 10 \
    > "$heard" &
listener=$!
sleep 2
mosquitto_pub -u monitor -P "$MQTT_MONITOR_PASSWORD" -t "$topic" -m from-monitor
mosquitto_pub -u executor -P "$MQTT_EXECUTOR_PASSWORD" -t "$topic" -m from-executor
wait "$listener" || true

if [ "$(cat "$heard")" != from-executor ]; then
    echo "FAIL: expected only the executor's message, got: $(cat "$heard")" >&2
    exit 1
fi
CHECK

echo "OK: the broker asks for a user and applies the ACL."
