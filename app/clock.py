"""Injectable clock: business time never reads the wall clock directly."""

from __future__ import annotations

import datetime as dt
from typing import Callable


class Clock:
    """Holds an offset applied on top of a monotonic base captured at startup."""

    def __init__(self, start: dt.datetime | None = None) -> None:
        if start is None:
            start = dt.datetime(2026, 12, 1, 1, 0, tzinfo=dt.timezone.utc)
        self._offset = start

    def now(self) -> dt.datetime:
        return self._offset

    def today(self) -> dt.date:
        return self._offset.date()

    def advance(self, **kwargs) -> dt.datetime:
        delta = dt.timedelta(**kwargs)
        self._offset = self._offset + delta
        return self._offset

    def set(self, when: dt.datetime) -> dt.datetime:
        if when.tzinfo is None:
            when = when.replace(tzinfo=dt.timezone.utc)
        self._offset = when
        return self._offset

    def callable(self) -> Callable[[], dt.datetime]:
        return self.now

    def to_local(self, tz: dt.tzinfo) -> dt.datetime:
        return self._offset.astimezone(tz)
