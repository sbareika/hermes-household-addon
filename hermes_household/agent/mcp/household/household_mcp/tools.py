"""Tools shared by both servers."""

from __future__ import annotations

from mcp.server.mcpserver import MCPServer

from .app import Context, logged


def register_items_find(server: MCPServer, ctx: Context) -> None:
    @server.tool()
    @logged(ctx, "items_find")
    def items_find(date_from: str, date_to: str, kind: str | None = None) -> list[dict]:
        """List Family calendar entries whose calendar date is within the range (YYYY-MM-DD, inclusive).

        The calendar date is the event date, the due date of a deadline, and due date minus lead time
        for a reminder. kind filters to event, deadline or reminder. Each entry has ref (short
        reference), kind, title, date, start, due, amount, invitation_uid, possibly_cancelled, sources,
        family_edited and summary_ru. Entries added by hand have kind "manual".
        """
        return ctx.calendar().find(date_from, date_to, kind)
