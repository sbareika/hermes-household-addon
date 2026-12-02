"""Commands run by scheduled script jobs.

    gate             handles mail that needs no model; prints a count for the intake agent run, or wakes nobody
    retention        moves old processed mail to the bin, then lists mail newly marked failed
    parro-monitor    runs the Parro sync, queues new photos, prints a snapshot of the archive state
    parro-photos     sends the queued Parro photos to the family chat

Scripts never involve a model, so untrusted sender and subject text has no path to one here.
"""

from __future__ import annotations

import argparse
import sys

from . import parro
from .app import Context

SILENT = '{"wakeAgent": false}'
SECTION_LIMIT = 15


def gate(ctx: Context) -> str:
    """Handles mail that needs no model. Wakes the agent with a count only: mail text never enters the prompt."""
    pending = ctx.intake().prefilter()
    if not pending:
        return SILENT
    noun = "message" if len(pending) == 1 else "messages"
    return f"{len(pending)} new {noun}. Process them as the mail-intake skill says."


def _line(row: dict) -> str:
    sender = (row.get("sender") or "?")[:60]
    subject = " ".join((row.get("subject") or "").split())[:90]
    reason = f"правило {row['rule']}" if row.get("rule") else row.get("reason") or ""
    reason = " ".join(reason.split())[:80]
    return f"• {sender} — «{subject}»" + (f" ({reason})" if reason else "")


def retention(ctx: Context) -> str:
    ctx.intake().retention_run()
    failed = ctx.store.unreported_failures()
    if not failed:
        return ""
    lines = [_line(r) for r in failed[:SECTION_LIMIT]]
    if len(failed) > SECTION_LIMIT:
        lines.append(f"…и ещё {len(failed) - SECTION_LIMIT}")
    ctx.store.mark_reported([r["gmail_id"] for r in failed])
    return "Почта бота: не удалось обработать, письма остались в ящике бота:\n" + "\n".join(lines)


def main(argv: list[str] | None = None, ctx: Context | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("gate", "retention", "parro-monitor", "parro-photos"))
    args = parser.parse_args(argv)
    try:
        if args.command == "parro-monitor":
            text = parro.monitor(parro.ParroSettings.from_env())
        elif args.command == "parro-photos":
            parro.deliver_photos(parro.ParroSettings.from_env())
            text = ""
        else:
            ctx = ctx or Context.from_env()
            text = gate(ctx) if args.command == "gate" else retention(ctx)
    except Exception as exc:  # a non-zero exit makes Hermes deliver an error alert
        print(f"household {args.command} failed: {exc}", file=sys.stderr)
        return 1
    if text:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
