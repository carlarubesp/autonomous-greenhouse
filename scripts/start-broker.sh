#!/bin/sh
# Entry point of the broker container: write the password file from the
# MQTT_*_PASSWORD variables, hashed, and start Mosquitto (ADR-0012).
# The files live in memory (tmpfs) and only the mosquitto user can read them.
set -eu
umask 077

# Only the tests change it: mosquitto.conf has the same path.
dir=${BROKER_RUN_DIR:-/run/mosquitto}

for user in monitor analyzer planner executor simulator operator healthcheck; do
    name="MQTT_$(echo "$user" | tr '[:lower:]' '[:upper:]')_PASSWORD"
    password=$(printenv "$name" || true)
    if [ -z "$password" ]; then
        echo "$name is not set; run 'make env'" >&2
        exit 1
    fi
    case $password in
        *[!A-Za-z0-9_-]*)
            # mosquitto_passwd would cut "abc:def" to "abc" without a warning.
            echo "$name can only have letters, digits, _ and -" >&2
            exit 1
            ;;
    esac
    printf '%s:%s\n' "$user" "$password"
    # Mosquitto does not need them in its environment.
    unset "$name"
done > "$dir/passwd"
mosquitto_passwd -U "$dir/passwd"

cp /mosquitto/config/mosquitto.acl "$dir/acl"
chown -R mosquitto:mosquitto "$dir"

exec mosquitto -c /mosquitto/config/mosquitto.conf
