"""Scheduled script entry point. The code lives in household_mcp.parro."""
import os
import sys

sys.path.insert(0, os.environ.get("HOUSEHOLD_CODE", "/opt/household/agent/mcp/household"))

from household_mcp.cli import main  # noqa: E402

sys.exit(main(["parro-monitor"]))
