"""Print the tools the model can actually use, as Hermes itself resolves them.

Run it inside the add-on container:

    /opt/hermes/.venv/bin/python /opt/household/agent/check/effective_tools.py

It lists the Telegram chat session and every scheduled job in $HERMES_HOME/cron/jobs.json. Only
memory, the household tools and (when Parro is on) the Parro read tools may appear; anything else
means the toolset configuration is wrong.

For Parro it also fails when a parro_ tool outside the read-only include-list is visible, when any
PARRO_ALLOW_* switch is set (in this environment or in the parro server entry), or when the
household-parro job has any tool other than the Parro and intake tools (for example web or vision).
"""

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, "/opt/hermes")
sys.path.insert(0, os.environ.get("ADDON_DIR", "/opt/household"))

from cron.scheduler import _resolve_cron_enabled_toolsets  # noqa: E402
from hermes_cli.config import load_config  # noqa: E402
from hermes_cli.tools_config import _get_platform_tools  # noqa: E402
from model_tools import get_tool_definitions  # noqa: E402
from render_config import PARRO_TOOLS  # noqa: E402  (the same list the config is rendered from)
from tools.mcp_tool_discovery import discover_mcp_tools  # noqa: E402

PARRO_PREFIX = "mcp__parro__"
ALLOWED = ("memory", "mcp__household_intake__", "mcp__household_family__", PARRO_PREFIX)
# Jobs that read untrusted content must not be able to write memory.
NO_MEMORY = ("cron job household-mail-intake", "cron job household-due-digest", "cron job household-parro")
# The Parro text job reads Parro and writes household items, nothing else.
PARRO_JOB = "cron job household-parro"
PARRO_JOB_ALLOWED = (PARRO_PREFIX, "mcp__household_intake__")


def tools_for(toolsets: list[str]) -> list[str]:
    definitions = get_tool_definitions(enabled_toolsets=toolsets, quiet_mode=True)
    return sorted(d["function"]["name"] for d in definitions)


def parro_switches(config: dict) -> list[str]:
    """Every PARRO_ALLOW_* switch that is set here or in the parro server entry (each one adds write tools)."""
    server_env = ((config.get("mcp_servers") or {}).get("parro") or {}).get("env") or {}
    return sorted({key for key in (*os.environ, *server_env) if key.startswith("PARRO_ALLOW_")})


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
    switches = parro_switches(config)
    if switches:
        print(f"Parro write switches are set: {', '.join(switches)}", file=sys.stderr)
        unexpected = True
    for label, toolsets in sessions.items():
        names = tools_for(toolsets)
        print(f"{label}:")
        for name in names:
            print(f"  {name}")
        unexpected |= any(not name.startswith(ALLOWED) for name in names)
        for name in names:
            if name.startswith(PARRO_PREFIX) and name[len(PARRO_PREFIX):] not in PARRO_TOOLS:
                print(f"  ^ {name} is not in the Parro include-list", file=sys.stderr)
                unexpected = True
        if label == PARRO_JOB and any(not name.startswith(PARRO_JOB_ALLOWED) for name in names):
            print(f"  ^ {label} may only have Parro and intake tools", file=sys.stderr)
            unexpected = True
        if label in NO_MEMORY and "memory" in names:
            print(f"  ^ {label} must not have memory", file=sys.stderr)
            unexpected = True
    if unexpected:
        print("\nUNEXPECTED TOOLS FOUND. Fix the toolset configuration before use.", file=sys.stderr)
        return 1
    print("\nOnly memory, household and read-only Parro tools are available.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
