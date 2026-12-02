"""Create, update and retire the scheduled jobs shipped with the add-on.

Runs as the agent user at every start, after render_config.py. Jobs are matched by name; the
runtime state of a job (next run, paused, last status) is never touched, so pausing a job in the
dashboard or with `hermes cron pause` survives restarts.

The one exception: a job that names a feature in `requires` (for example "parro") is paused while that
feature is off in settings.json, and resumed when it is on again. Only a pause made here is undone here:
it carries the reason below, so a pause made by hand stays.
"""

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.environ.get("HERMES_AGENT_DIR", "/opt/hermes"))

AGENT_DIR = Path(os.environ.get("ADDON_AGENT_DIR", "/opt/household/agent"))
HOUSEHOLD_DIR = Path(os.environ.get("HOUSEHOLD_DIR", "/config/household"))
PREFIX = "household-"
FEATURE_OFF = "household: the add-on option for this feature is off"
SYNCED = (
    "prompt", "skills", "script", "monitor_script", "no_agent", "enabled_toolsets", "deliver", "failure_deliver", "timezone",
)


def resolve(value, placeholders: dict):
    if isinstance(value, str):
        for key, replacement in placeholders.items():
            value = value.replace(key, replacement)
    return value


def feature_enabled(settings: dict, feature: str) -> bool:
    return bool((settings.get(feature) or {}).get("enabled"))


def desired_jobs(definitions: dict, settings: dict) -> list[dict]:
    placeholders = {
        "@NOTICE@": settings["notice_target"],
        "@MAINTAINER@": settings["maintainer_target"],
    }
    jobs = []
    for raw in definitions["jobs"]:
        job = {key: resolve(value, placeholders) for key, value in raw.items()}
        job["_on"] = feature_enabled(settings, job["requires"]) if job.get("requires") else True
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
        on = job.pop("_on")
        job.pop("requires", None)
        if current is None:
            fields = {k: v for k, v in job.items() if v not in ("", None) or k == "prompt"}
            if not on:
                fields.update(paused=True, paused_reason=FEATURE_OFF)
            cron.create_job(**fields)
            print(f"[household] created job {job['name']}" + ("" if on else " (paused: its feature is off)"))
            continue
        if not on and current.get("enabled", True):
            cron.pause_job(current["id"], FEATURE_OFF)
            print(f"[household] paused job {job['name']}: its feature is off")
        elif on and not current.get("enabled", True) and current.get("paused_reason") == FEATURE_OFF:
            cron.resume_job(current["id"])
            print(f"[household] resumed job {job['name']}")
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
