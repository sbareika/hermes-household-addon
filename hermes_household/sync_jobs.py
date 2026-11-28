"""Create, update and retire the scheduled jobs shipped with the add-on.

Runs as the agent user at every start, after render_config.py. Jobs are matched by name; the
runtime state of a job (next run, paused, last status) is never touched, so pausing a job in the
dashboard or with `hermes cron pause` survives restarts.
"""

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.environ.get("HERMES_AGENT_DIR", "/opt/hermes"))

AGENT_DIR = Path(os.environ.get("ADDON_AGENT_DIR", "/opt/household/agent"))
HOUSEHOLD_DIR = Path(os.environ.get("HOUSEHOLD_DIR", "/config/household"))
PREFIX = "household-"
SYNCED = ("prompt", "skills", "script", "no_agent", "enabled_toolsets", "deliver", "failure_deliver", "timezone")


def resolve(value, placeholders: dict):
    if isinstance(value, str):
        for key, replacement in placeholders.items():
            value = value.replace(key, replacement)
    return value


def desired_jobs(definitions: dict, settings: dict) -> list[dict]:
    placeholders = {
        "@NOTICE@": settings["notice_target"],
        "@MAINTAINER@": settings["maintainer_target"],
    }
    jobs = []
    for raw in definitions["jobs"]:
        job = {key: resolve(value, placeholders) for key, value in raw.items()}
        job.setdefault("timezone", settings["timezone"])
        job.setdefault("no_agent", False)
        jobs.append(job)
    return jobs


def main() -> int:
    from cron import jobs as cron

    definitions = json.loads((AGENT_DIR / "cron" / "jobs.json").read_text(encoding="utf-8"))
    settings = json.loads((HOUSEHOLD_DIR / "settings.json").read_text(encoding="utf-8"))
    wanted = desired_jobs(definitions, settings)
    existing = {job["name"]: job for job in cron.list_jobs(include_disabled=True) if str(job.get("name", "")).startswith(PREFIX)}

    for job in wanted:
        current = existing.get(job["name"])
        if current is None:
            cron.create_job(**{k: v for k, v in job.items() if v not in ("", None) or k == "prompt"})
            print(f"[household] created job {job['name']}")
            continue
        updates = {key: job[key] for key in SYNCED if key in job and (current.get(key) or None) != (job[key] or None)}
        if cron.parse_schedule(job["schedule"]) != current.get("schedule"):
            updates["schedule"] = job["schedule"]
        if updates:
            cron.update_job(current["id"], updates)
            print(f"[household] updated job {job['name']}: {', '.join(sorted(updates))}")

    names = {job["name"] for job in wanted}
    for name, job in existing.items():
        if name not in names:
            cron.remove_job(job["id"])
            print(f"[household] removed retired job {name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
