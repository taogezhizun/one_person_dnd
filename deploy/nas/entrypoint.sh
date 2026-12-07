#!/bin/sh
set -eu

: "${DND_PUBLIC_ORIGIN:?Set the verified external HTTPS origin}"
: "${DND_AUTH_PASSWORD_HASH:?Set the private owner password hash}"
: "${DND_AUTH_SESSION_SECRET:?Set a private random session secret}"

export DND_AUTH_REQUIRED=1 DND_AUTH_COOKIE_SECURE=1
export DND_DATA_DIR=/data DND_CONFIG_PATH=/data/api_config.ini
umask 077
python -c 'from one_person_dnd.web.auth import AuthSettings; AuthSettings.from_env()'
exec python -m one_person_dnd --host 0.0.0.0 --port 8000 --allow-non-loopback --no-browser
