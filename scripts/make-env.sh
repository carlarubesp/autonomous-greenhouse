#!/usr/bin/env bash
# Create .env from .env.example with a random password for each broker user.
# An existing .env is never changed.
set -euo pipefail

cd "$(dirname "$0")/.."

required=$(grep -oE '^MQTT_[A-Z]+_PASSWORD' .env.example)

if [ -e .env ]; then
    missing=""
    for name in $required; do
        grep -qE "^$name=[A-Za-z0-9_-]+$" .env || missing="$missing $name"
    done
    if [ -n "$missing" ]; then
        {
            echo ".env already exists and is not changed, but these are missing or not valid:"
            printf '  %s\n' $missing
            echo "Set them by hand, with only letters, digits, _ and -"
            echo "(for example with: openssl rand -hex 24)."
        } >&2
        exit 1
    fi
    echo ".env already exists and has valid passwords; nothing changed."
    exit 0
fi

umask 077
# Written aside first, so a failure halfway does not leave a partial .env.
trap 'rm -f .env.tmp' EXIT
while IFS= read -r line; do
    if [[ $line =~ ^MQTT_[A-Z]+_PASSWORD=$ ]]; then
        line+=$(head -c 24 /dev/urandom | od -An -v -tx1 | tr -d ' \n')
    fi
    printf '%s\n' "$line"
done < .env.example > .env.tmp
mv .env.tmp .env
echo "Created .env with a random password for each broker user."
