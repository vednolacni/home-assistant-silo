"""A small library in the fake server, and the sample answers made from it.

``tests/fixtures/library/`` holds one answer of each command, as the library
card receives it. The tests that import this module, here and in ``tests/ha``,
compare the code's answers with those files, so the two cannot drift apart.

After a wanted change, write the files anew and read the difference:

    SILOMATIC_WRITE_SAMPLES=1 python -m pytest tests/core/test_library_samples.py
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
import contextlib
import json
from pathlib import Path
import re
from typing import TYPE_CHECKING, Any

import aiohttp

from tests.fake_silo import FakeSilo

if TYPE_CHECKING:
    from custom_components.silomatic.browse import LibraryReader

FOLDER = Path(__file__).resolve().parents[1] / "fixtures" / "library"
SERVER = "http://silo.local:8070"
ENTRY_ID = "sample-entry"
SIGNATURE = "sample-signature"

MOVIE = "movie-sample-1"
SERIES = "series-sample-1"
STARTED = "episode-sample-3"
PROPOSED = "episode-sample-4"
BARE = "movie-sample-2"

#: What each file is the answer to. ``overview`` and the error have no entry.
REQUESTS: dict[str, dict[str, Any]] = {
    "items": {"command": "items", "source": "continue_watching", "limit": 5},
    "item_movie": {"command": "item", "content_id": MOVIE},
    "item_series": {"command": "item", "content_id": SERIES},
    "episodes": {"command": "episodes", "series_id": SERIES, "season_number": 1},
}


@contextlib.asynccontextmanager
async def reader_for(
    silo: FakeSilo, clock: Callable[[], float]
) -> AsyncIterator[tuple[LibraryReader, str]]:
    """A reader on the fake server and the id of the owner's first profile."""
    from custom_components.silomatic.browse import LibraryReader
    from custom_components.silomatic.hub import build_hub

    key = silo.add_key(scopes=("catalog:read", "watch:read", "watch:write"))
    async with aiohttp.ClientSession() as session:
        hub = await build_hub(session, silo.url, [key])
        silo.clear_requests()
        yield LibraryReader(hub, clock), silo.profiles[silo.owner["id"]][0]["id"]


def read(name: str) -> Any:
    """One sample answer."""
    return json.loads((FOLDER / f"{name}.json").read_text("utf-8"))


def write(name: str, answer: Any) -> None:
    """Replace a sample answer."""
    text = json.dumps(answer, indent=2, ensure_ascii=False)
    (FOLDER / f"{name}.json").write_text(f"{text}\n", "utf-8", newline="\n")


def neutral(answer: Any, *, server: str, entry_id: str, profile_id: str) -> Any:
    """Put sample values where an answer names this test's server and entry."""
    text = json.dumps(answer).replace(server, SERVER).replace(entry_id, ENTRY_ID)
    text = text.replace(f"/{profile_id}/", "/sample-profile/")
    text = re.sub(r"authSig=[^\"&]+", f"authSig={SIGNATURE}", text)
    data = json.loads(text)
    if isinstance(data, dict) and data.get("next_cursor"):
        # It holds a fingerprint of the profile.
        data["next_cursor"] = "sample-cursor"
    return data


def art(name: str) -> dict[str, str]:
    """Poster and backdrop of a title, linked as Silo links them."""
    query = "exp=1924992000&sig=5a17"
    return {
        "poster_url": f"/api/v2/artwork/{name}/poster?{query}",
        "poster_thumbhash": "3OcRJYB4d3h/iIeHeEh3eIhw+j2w",
        "backdrop_url": f"/api/v2/artwork/{name}/backdrop?{query}",
        "backdrop_thumbhash": "HBkSHYSIeHiPiHh8eJd4eTN0EEQG",
    }


def fill(silo: FakeSilo) -> None:
    """Put the library the samples show into a fake server."""
    movies = silo.add_library("Movies", library_id="1")
    shows = silo.add_library("Shows", kind="series", library_id="2")
    query = "exp=1924992000&sig=5a17"
    movie = silo.add_item(
        "Granite Tide",
        content_id=MOVIE,
        library=movies,
        year=2024,
        added_at="2026-12-20T18:30:00.000Z",
        runtime=127,
        genres=["Drama", "Mystery"],
        content_rating="PG-13",
        rating_tmdb=7.4,
        rating_imdb=7.1,
        overview="A harbour pilot finds a chart that shows tomorrow's coastline.",
        tagline="The sea keeps its own time.",
        studios=["Lantern Bay Pictures"],
        cast=[
            {"name": "Ada Quill", "character": "Mara Venn", "order": 0},
            {"name": "Tomas Reed", "order": 1},
        ],
        videos=[
            {
                "kind": "trailer",
                "site": "youtube",
                "site_key": "aB3_dE5-gH7",
                "is_official": True,
            }
        ],
        versions=[
            {
                "file_id": "11",
                "file_name": "granite.tide.2024.mkv",
                "file_path": "/srv/media/movies/granite.tide.2024.mkv",
                "resolution": "2160p",
                "hdr": True,
                "codec_video": "hevc",
                "codec_audio": "truehd",
            },
            {
                "file_id": "12",
                "resolution": "1080p",
                "hdr": False,
                "codec_video": "h264",
                "codec_audio": "aac",
            },
        ],
        overlay_summary={
            "resolution": "4K",
            "hdr": "Dolby Vision",
            "audio": "TrueHD",
            "audio_channels": "7.1",
            "container": "MKV",
        },
        position_seconds=1800.0,
        duration_seconds=7620.0,
        **art(MOVIE),
    )
    series = silo.add_item(
        "Paper Lighthouses",
        content_id=SERIES,
        kind="series",
        library=shows,
        year=2022,
        added_at="2026-12-18T09:00:00.000Z",
        genres=["Comedy"],
        rating_tmdb=8.1,
        overview="Five keepers share one lamp and no plan.",
        user_state={"watched_count": 3, "unplayed_count": 5},
        **art(SERIES),
    )
    episode = {
        "kind": "episode",
        "library": shows,
        "series_id": SERIES,
        "series_title": "Paper Lighthouses",
        "season_number": 1,
        "runtime": 31,
        "poster_is_episode_still": False,
        "season_poster_url": f"/api/v2/artwork/{SERIES}/season-1?{query}",
    }
    started = silo.add_item(
        "The Spare Bulb",
        content_id=STARTED,
        episode_number=3,
        added_at="2026-12-19T09:00:00.000Z",
        item_source="in_progress",
        position_seconds=612.5,
        duration_seconds=1860.0,
        backdrop_is_episode_still=False,
        **episode,
        **art(STARTED),
    )
    proposed = silo.add_item(
        "Fog <b>Rota</b>",
        content_id=PROPOSED,
        episode_number=4,
        added_at="2026-12-19T09:05:00.000Z",
        item_source="next_up",
        overview="Somebody has to stay awake.",
        backdrop_is_episode_still=True,
        **episode,
        **art(PROPOSED),
    )
    bare = silo.add_item(
        "Untitled Reel", content_id=BARE, library=movies, added_at="2026-12-01T09:00:00.000Z"
    )
    last = silo.add_item("Quiet Orchard", content_id="movie-sample-3", library=movies)
    silo.add_home_section("Continue Watching", [movie, series, started, proposed, bare, last])
    still = {"still_is_episode_still": True, "still_thumbhash": "1QcSHQRnh493V4dIh4eXh1h4kJUI"}
    silo.add_season(
        series,
        1,
        [
            {
                "content_id": f"episode-sample-{number}",
                "title": title,
                "runtime": 31,
                "air_date": f"2022-03-0{number}",
                "overview": "The lamp needs a new keeper.",
                "still_url": f"/api/v2/artwork/episode-sample-{number}/still?{query}",
                "overlay_summary": {"resolution": "1080p", "audio": "AAC", "audio_channels": "2.0"},
                "files": [{"file_id": str(number), "file_name": f"e{number}.mkv"}],
                **still,
                **state,
            }
            for number, title, state in (
                (1, "Matchsticks", {"user_data": {"played": True, "watched_count": 1}}),
                (2, "Low Water", {"user_data": {"played": True, "watched_count": 1}}),
                (
                    3,
                    "The Spare Bulb",
                    {
                        "user_data": {
                            "played": False,
                            "is_in_progress": True,
                            "position_seconds": 612.5,
                            "duration_seconds": 1860.0,
                        }
                    },
                ),
                (4, "Fog <b>Rota</b>", {}),
            )
        ],
        content_id="season-sample-1",
        poster_url=f"/api/v2/artwork/{SERIES}/season-1?{query}",
        user_data={"played": False, "watched_count": 3, "unplayed_count": 5},
    )
    silo.add_season(series, 0, [{"title": "Making the Lamp"}], title="Specials", is_specials=True)
    silo.favorites.add((silo.owner["id"], silo.profiles[silo.owner["id"]][0]["id"], MOVIE))
