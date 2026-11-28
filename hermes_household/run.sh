#!/bin/sh
# Entry point: render the Hermes config from the add-on options, then hand
# over to the upstream entrypoint. exec keeps PID 1, which s6-overlay needs.
set -eu

python3 /opt/household/render_config.py
# The scheduled jobs are Hermes data (HERMES_HOME/cron), so the agent user creates them. A failure
# here must not stop the add-on: chat keeps working and the log names the problem.
/command/s6-setuidgid hermes python3 /opt/household/sync_jobs.py || echo "[household] WARNING: could not sync the scheduled jobs" >&2
exec /opt/hermes/docker/entrypoint-dispatch.sh "$@"
