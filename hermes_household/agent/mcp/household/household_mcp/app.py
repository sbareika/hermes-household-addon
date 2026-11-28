"""Wiring shared by the two MCP servers."""

from __future__ import annotations

import functools
from dataclasses import dataclass, field

from .calendar_sync import FamilyCalendar
from .google import CalendarApi, GmailApi, GoogleHttp, TokenSource
from .intake import Intake
from .settings import Settings
from .store import Store


class SetupError(Exception):
    pass


@dataclass
class Context:
    settings: Settings
    store: Store
    _transport: GoogleHttp | None = field(default=None, repr=False)
    _intake: Intake | None = field(default=None, repr=False)
    _calendar: FamilyCalendar | None = field(default=None, repr=False)

    @classmethod
    def from_env(cls) -> "Context":
        settings = Settings.from_env()
        return cls(settings, Store(settings.db_file))

    def transport(self) -> GoogleHttp:
        if self._transport is None:
            self._transport = GoogleHttp(self.settings.calendar_id, TokenSource(self.settings.token_file))
        return self._transport

    def intake(self) -> Intake:
        if self._intake is None:
            self._intake = Intake(GmailApi(self.transport()), self.store, self.settings)
        return self._intake

    def calendar(self) -> FamilyCalendar:
        if not self.settings.calendar_id:
            raise SetupError("the Family calendar ID is not configured (add-on option family_calendar_id)")
        if self._calendar is None:
            api = CalendarApi(self.transport(), self.settings.calendar_id)
            self._calendar = FamilyCalendar(api, self.store, self.settings)
        return self._calendar


def logged(ctx: Context, name: str):
    """Records every tool call in the local call log, with the arguments but never the results."""

    def decorate(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            summary = ", ".join(f"{k}={str(v)[:60]}" for k, v in kwargs.items())
            try:
                result = fn(*args, **kwargs)
            except Exception as exc:
                ctx.store.log_call(name, f"{summary} | ERROR {exc}", False)
                raise
            ctx.store.log_call(name, summary, True)
            return result

        return wrapper

    return decorate
