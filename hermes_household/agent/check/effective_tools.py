"""Print the tools the model can actually use, as Hermes itself resolves them.

Run it inside the add-on container:

    /opt/hermes/.venv/bin/python /opt/household/agent/check/effective_tools.py

It lists the Telegram chat session and every scheduled job in $HERMES_HOME/cron/jobs.json. Only
memory and the household tools may appear; anything else means the toolset configuration is wrong.
"""

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, "/opt/hermes")

from cron.scheduler import _resolve_cron_enabled_toolsets  # noqa: E402
from hermes_cli.config import load_config  # noqa: E402
from hermes_cli.tools_config import _get_platform_tools  # noqa: E402
from model_tools import get_tool_definitions  # noqa: E402
from tools.mcp_tool_discovery import discover_mcp_tools  # noqa: E402

ALLOWED = ("memory", "mcp__household_intake__", "mcp__household_family__")
# Jobs that read untrusted content must not be able to write memory.
NO_MEMORY = ("cron job household-mail-intake", "cron job household-due-digest")


def tools_for(toolsets: list[str]) -> list[str]:
    definitions = get_tool_definitions(enabled_toolsets=toolsets, quiet_mode=True)
    return sorted(d["function"]["name"] for d in definitions)


def main() -> int:
    config = load_config()
    discover_mcp_tools()
    sessions = {"telegram chat": sorted(_get_platform_tools(config, "telegram"))}
    jobs_file = Path(os.environ.get("HERMES_HOME", "/config/hermes")) / "cron" / "jobs.json"
    jobs = json.loads(jobs_file.read_text(encoding="utf-8")).get("jobs", []) if jobs_file.exists() else []
    for job in jobs:
        sessions[f"cron job {job.get('name') or job.get('id')}"] = _resolve_cron_enabled_toolsets(job, config)
    sessions["cron job without its own toolsets"] = _resolve_cron_enabled_toolsets({}, config)

    unexpected = False
    for label, toolsets in sessions.items():
        names = tools_for(toolsets)
        print(f"{label}:")
        for name in names:
            print(f"  {name}")
        unexpected |= any(not name.startswith(ALLOWED) for name in names)
        if label in NO_MEMORY and "memory" in names:
            print(f"  ^ {label} must not have memory", file=sys.stderr)
            unexpected = True
    if unexpected:
        print("\nUNEXPECTED TOOLS FOUND. Fix the toolset configuration before use.", file=sys.stderr)
        return 1
    print("\nOnly memory and household tools are available.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
