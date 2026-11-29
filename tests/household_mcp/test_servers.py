import asyncio

import pytest

pytest.importorskip("mcp")

from household_mcp import family_server, intake_server  # noqa: E402
from household_mcp.app import Context  # noqa: E402

INTAKE_TOOLS = {"mail_fetch_batch", "mail_get_content", "mail_mark", "items_find", "item_upsert", "mail_retention_run"}
FAMILY_TOOLS = {"items_find", "item_update_by_family", "item_remove_by_family", "digest_due"}


def tool_names(server) -> set[str]:
    return {tool.name for tool in asyncio.run(server.list_tools())}


def test_intake_server_has_exactly_the_design_tools(settings, store):
    assert tool_names(intake_server.build(Context(settings, store))) == INTAKE_TOOLS


def test_family_server_has_exactly_the_design_tools(settings, store):
    assert tool_names(family_server.build(Context(settings, store))) == FAMILY_TOOLS


def test_intake_server_cannot_remove_entries(settings, store):
    names = tool_names(intake_server.build(Context(settings, store)))
    assert not any("remove" in n or "delete" in n for n in names)
