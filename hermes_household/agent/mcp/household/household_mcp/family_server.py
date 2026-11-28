"""household-family: the tools of family chat and the daily digest. Callers are family members."""

from __future__ import annotations

from mcp.server.mcpserver import MCPServer

from .app import Context, logged
from .tools import register_items_find


def build(ctx: Context | None = None) -> MCPServer:
    ctx = ctx or Context.from_env()
    server = MCPServer("household-family")

    register_items_find(server, ctx)

    @server.tool()
    @logged(ctx, "item_update_by_family")
    def item_update_by_family(ref: str, fields: dict, member: str) -> dict:
        """Change an entry at a family member's request. ref is the short reference (for example a3f).
        fields may contain title, location, and for events start, end (date or local date-time such as 2027-02-02T19:30)
        or time (HH:MM, keeps the date); for deadlines and reminders due (YYYY-MM-DD). member is who
        asked. The change is recorded as a family edit, which automatic updates will not overwrite."""
        return ctx.calendar().update_by_family(ref, fields, member)

    @server.tool()
    @logged(ctx, "item_remove_by_family")
    def item_remove_by_family(ref: str, member: str) -> dict:
        """Remove an entry at a family member's request. The item is remembered as removed, so later
        emails about it do not recreate it. Only call this when a family member explicitly asks."""
        return ctx.calendar().remove_by_family(ref, member)

    @server.tool()
    @logged(ctx, "digest_due")
    def digest_due(date: str) -> dict:
        """Items to nudge about on the given date (YYYY-MM-DD): deadlines due in their lead time
        (7 days by default) or tomorrow, and reminders whose calendar entry is that day. Possibly
        cancelled entries are left out. Returns an empty list when there is nothing to report."""
        return ctx.calendar().digest_due(date)

    return server


def main() -> None:
    build().run()


if __name__ == "__main__":
    main()
