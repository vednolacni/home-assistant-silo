"""Viewing of one day: per profile, in total, and over several pages."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import date, timedelta
from typing import Any

import pytest

from custom_components.silomatic.api import SiloApiError, SiloClient, SiloPermissionError
from custom_components.silomatic.insights import MAX_PAGES, DayViewing, Viewing, read_day
from tests.fake_silo import FakeSilo

TODAY = date(2026, 12, 20)


async def read(client: SiloClient, day: date = TODAY) -> DayViewing:
    return await read_day(
        day, lambda limit, offset: client.people_insights(day, "UTC", limit=limit, offset=offset)
    )


async def test_one_read_answers_for_everybody(silo: FakeSilo, monitor_client: SiloClient) -> None:
    ines = silo.add_user("ines", profiles=("Ines", "Kids"))
    main, kids = silo.profiles[ines["id"]]
    silo.add_viewing(TODAY, 3600)
    silo.add_viewing(TODAY, 1200, user=ines, profile=main)
    silo.add_viewing(TODAY, 600, plays=2, user=ines, profile=main)

    viewing = await read(monitor_client)

    owner = silo.profiles[silo.owner["id"]][0]
    assert viewing.day == TODAY
    assert viewing.total == Viewing(5400, 4)
    assert viewing.of((silo.owner["id"], owner["id"])) == Viewing(3600, 1)
    assert viewing.of((ines["id"], main["id"])) == Viewing(1800, 3)
    # Silo does not list a profile that watched nothing.
    assert (ines["id"], kids["id"]) not in viewing.profiles
    assert viewing.of((ines["id"], kids["id"])) == Viewing(0, 0)
    assert len(silo.requests_to("/admin/insights/people")) == 1


async def test_a_new_day_starts_at_zero(silo: FakeSilo, monitor_client: SiloClient) -> None:
    silo.add_viewing(TODAY, 3600)

    tomorrow = await read(monitor_client, TODAY + timedelta(days=1))

    assert tomorrow == DayViewing(TODAY + timedelta(days=1), Viewing(), {})
    assert (await read(monitor_client)).total.seconds == 3600


async def test_accounts_are_read_page_after_page(
    silo: FakeSilo, monitor_client: SiloClient
) -> None:
    for number in range(5):
        silo.add_viewing(TODAY, 60, user=silo.add_user(f"user{number}", profiles=("Main",)))
    silo.max_page_size = 2

    viewing = await read(monitor_client)

    assert viewing.total == Viewing(300, 5)
    assert [sent.query["offset"] for sent in silo.requests_to("/admin/insights/people")] == [
        "0",
        "2",
        "4",
    ]


async def test_an_account_that_moves_to_another_page_counts_once() -> None:
    """The list may be sorted anew between two pages."""
    row = {"user_id": "1", "watch_seconds": 60, "plays": 1}

    async def people(limit: int, offset: int) -> Mapping[str, Any]:
        return {"accounts": [row], "total_accounts": 2}

    assert (await read_day(TODAY, people)).total == Viewing(60, 1)


async def test_pages_without_an_end_are_bounded() -> None:
    asked: list[int] = []

    async def people(limit: int, offset: int) -> Mapping[str, Any]:
        asked.append(offset)
        return {"accounts": [{"user_id": str(offset)}], "total_accounts": 10**9}

    await read_day(TODAY, people)

    assert len(asked) == MAX_PAGES


@pytest.mark.parametrize(
    "document",
    [
        {},
        {"accounts": None},
        {"accounts": ["x", {"user_id": "1", "watch_seconds": "60", "plays": True}]},
        {"accounts": [{"watch_seconds": -5, "plays": float("nan"), "profiles": {}}]},
    ],
)
async def test_an_odd_document_counts_as_nothing(document: dict[str, Any]) -> None:
    async def people(limit: int, offset: int) -> Mapping[str, Any]:
        return document

    assert (await read_day(TODAY, people)).total == Viewing(0, 0)


async def test_who_may_read_and_what_a_range_needs(
    silo: FakeSilo, make_client: Callable[..., SiloClient], monitor_client: SiloClient
) -> None:
    with pytest.raises(SiloPermissionError):
        await read(make_client(silo.add_key(scopes=("catalog:read",))))
    with pytest.raises(SiloApiError) as refused:
        await monitor_client.request("GET", "/admin/insights/people", params={"range": "custom"})
    assert refused.value.status == 422
