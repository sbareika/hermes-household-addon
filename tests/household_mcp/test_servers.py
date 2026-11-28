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


def test_failed_tool_call_is_logged_with_its_error(settings, store):
    from household_mcp.app import logged

    ctx = Context(settings, store)

    @logged(ctx, "item_upsert")
    def failing(item):
        raise ValueError("start is required")

    with pytest.raises(ValueError):
        failing(item={"kind": "event"})
    import sqlite3

    [(tool, ok, summary)] = sqlite3.connect(store.path).execute("SELECT tool, ok, summary FROM calls").fetchall()
    assert (tool, ok) == ("item_upsert", 0)
    assert "ERROR start is required" in summary
