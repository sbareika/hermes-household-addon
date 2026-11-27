#!/bin/sh
# Entry point: render the Hermes config from the add-on options, then hand
# over to the upstream entrypoint. exec keeps PID 1, which s6-overlay needs.
set -eu

python3 /opt/household/render_config.py
exec /opt/hermes/docker/entrypoint-dispatch.sh "$@"
