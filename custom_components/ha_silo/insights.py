"""How much was watched on one day, from Silo's viewing statistics.

One document answers for every account and profile at once. Silo counts a
viewing when it is over, and gives it to the day on which it began. This module
does not import Home Assistant.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import date
import math
from typing import Any, Final

#: Accounts of one page, the most Silo gives.
PAGE_ACCOUNTS: Final = 100
#: Pages read for one day. A server with more accounts than that is not at home.
MAX_PAGES: Final = 10

#: Reads one page: ``(limit, offset)``.
PeopleReader = Callable[[int, int], Awaitable[Mapping[str, Any]]]


@dataclass(frozen=True, slots=True)
class Viewing:
    """What was watched, by one profile or by all."""

    seconds: float = 0
    plays: int = 0


@dataclass(frozen=True, slots=True)
class DayViewing:
    """The viewing of one day."""

    day: date
    total: Viewing = Viewing()
    #: By account and profile id. Profile ids repeat across accounts.
    profiles: Mapping[tuple[str, str], Viewing] = field(default_factory=dict)

    def of(self, key: tuple[str, str]) -> Viewing:
        """Viewing of one profile. One that watched nothing is not in the document."""
        return self.profiles.get(key, Viewing())


def _amount(value: Any) -> float:
    """Read a number that cannot be negative; anything else counts as nothing."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    return value if math.isfinite(value) and value > 0 else 0


def _viewing(row: Mapping[str, Any]) -> Viewing:
    return Viewing(_amount(row.get("watch_seconds")), int(_amount(row.get("plays"))))


def _rows(document: Any, member: str) -> list[Mapping[str, Any]]:
    rows = document.get(member) if isinstance(document, Mapping) else None
    return [row for row in rows if isinstance(row, Mapping)] if isinstance(rows, list) else []


async def read_day(day: date, read_people: PeopleReader) -> DayViewing:
    """Read the viewing of one day, page after page."""
    accounts: dict[str, Viewing] = {}
    profiles: dict[tuple[str, str], Viewing] = {}
    offset = 0
    for _ in range(MAX_PAGES):
        document = await read_people(PAGE_ACCOUNTS, offset)
        rows = _rows(document, "accounts")
        for account in rows:
            user_id = str(account.get("user_id") or "")
            accounts[user_id] = _viewing(account)
            for profile in _rows(account, "profiles"):
                profiles[user_id, str(profile.get("profile_id") or "")] = _viewing(profile)
        offset += len(rows)
        if not rows or offset >= _amount(document.get("total_accounts")):
            break
    # Silo adds up the time but not the plays. Both sums are made here, so
    # that they always speak of the same accounts.
    total = Viewing(
        sum(viewing.seconds for viewing in accounts.values()),
        sum(viewing.plays for viewing in accounts.values()),
    )
    return DayViewing(day, total, profiles)
