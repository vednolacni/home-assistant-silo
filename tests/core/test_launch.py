"""How a title gets onto a TV: the exact call for each kind, and no other text in it."""

from __future__ import annotations

import shlex

import pytest

from custom_components.silomatic.launch import (
    INTEGRATIONS,
    InvalidContentIdError,
    LaunchCall,
    Launcher,
    MissingAppIdError,
    UnknownLauncherError,
    build_call,
    is_app_id,
    is_content_id,
    is_tv,
    parse_content_id,
    read_launchers,
    store_launcher,
    suggest_host,
)

TV = Launcher("media_player.living_room_tv")
ROKU = Launcher("media_player.roku", "123456")

GOOD_IDS = (
    "a",
    "7",
    "movie-heat-1995",
    "local-3f2a9c",
    "tmdb:movie:949",
    "S01.E02_x",
    "a" * 128,
)
HOSTILE_IDS = (
    "",
    " ",
    ".",
    "..",
    "../../etc/passwd",
    "a/b",
    "a\\b",
    "a b",
    "a\tb",
    "a\nb",
    "heat\n",
    "\nheat",
    "a\x00b",
    "a'b",
    "';reboot;'",
    "a' ; reboot #",
    'a"b',
    "a`reboot`",
    "a$(reboot)",
    "a${IFS}b",
    "a;reboot",
    "a&reboot",
    "a|reboot",
    "a>b",
    "a<b",
    "a*",
    "a?x=1",
    "a#b",
    "a%27b",
    "a%2Fb",
    "a~b",
    "a@b",
    "a=b",
    "-n",
    "--user",
    "_a",
    ":a",
    "čšž",
    "\uff41bc",  # full-width letters
    "٣",  # a digit, but not an ASCII one
    "a\u202eb",
    "a\u200bb",
    "a" * 129,
    "https://example.org/x",
    "javascript:alert(1)",
    "silo://play/a",
    "silo://item/a",
)


# ------------------------------------------------------------------- the calls


@pytest.mark.parametrize("content_id", GOOD_IDS)
@pytest.mark.parametrize("integration", ["androidtv_remote", "apple_tv"])
def test_a_link_for_android_tv_remote_and_apple_tv(integration: str, content_id: str) -> None:
    assert build_call(integration, TV, content_id, "movie") == LaunchCall(
        "media_player",
        "play_media",
        TV.entity_id,
        {"media_content_type": "url", "media_content_id": f"silo://play/{content_id}"},
    )


@pytest.mark.parametrize("content_id", GOOD_IDS)
def test_a_command_for_the_android_debug_bridge(content_id: str) -> None:
    call = build_call("androidtv", TV, content_id, "movie")

    assert call == LaunchCall(
        "androidtv",
        "adb_command",
        TV.entity_id,
        {
            "command": "am start -a android.intent.action.VIEW "
            f"-d 'silo://play/{content_id}' org.siloserver.silo"
        },
    )
    # A shell reads the link as one word, whatever the id is.
    assert shlex.split(call.data["command"]) == [
        "am",
        "start",
        "-a",
        "android.intent.action.VIEW",
        "-d",
        f"silo://play/{content_id}",
        "org.siloserver.silo",
    ]


@pytest.mark.parametrize("media_type", ["movie", "episode"])
def test_an_app_with_parameters_for_a_roku(media_type: str) -> None:
    assert build_call("roku", ROKU, "movie-heat", media_type) == LaunchCall(
        "media_player",
        "play_media",
        "media_player.roku",
        {
            "media_content_type": "app",
            "media_content_id": "123456",
            "extra": {"content_id": "movie-heat", "media_type": media_type},
        },
    )


@pytest.mark.parametrize("media_type", [None, "", "url", "series", "movie&x=1"])
def test_a_roku_is_told_only_kinds_it_can_play(media_type: str | None) -> None:
    call = build_call("roku", ROKU, "movie-heat", media_type)
    assert call.data["extra"] == {"content_id": "movie-heat"}


@pytest.mark.parametrize("app_id", [None, "", "1 2", "../x", "a/b", "12\n"])
def test_a_roku_without_the_id_of_the_app(app_id: str | None) -> None:
    """``dev`` would be a guess, and wrong for an app from the store."""
    with pytest.raises(MissingAppIdError):
        build_call("roku", Launcher("media_player.roku", app_id), "movie-heat", "movie")


@pytest.mark.parametrize("integration", ["", "cast", "webostv", "silomatic", "ROKU"])
def test_another_integration_is_refused(integration: str) -> None:
    with pytest.raises(UnknownLauncherError):
        build_call(integration, TV, "movie-heat", "movie")


@pytest.mark.parametrize("integration", INTEGRATIONS)
@pytest.mark.parametrize("content_id", HOSTILE_IDS)
def test_no_call_is_built_for_a_hostile_id(integration: str, content_id: str) -> None:
    with pytest.raises(InvalidContentIdError):
        build_call(integration, ROKU, content_id, "movie")


@pytest.mark.parametrize("integration", INTEGRATIONS)
def test_no_call_is_built_for_what_is_no_text(integration: str) -> None:
    for value in (None, 7, b"heat", ["heat"]):
        with pytest.raises(InvalidContentIdError):
            build_call(integration, ROKU, value, "movie")  # type: ignore[arg-type]


# --------------------------------------------------------------------- the ids


@pytest.mark.parametrize("content_id", GOOD_IDS)
@pytest.mark.parametrize("form", ["{}", " {}\n", "silo://play/{}", "silo://item/{}"])
def test_an_id_is_found(form: str, content_id: str) -> None:
    assert parse_content_id(form.format(content_id)) == content_id
    # Only the id itself is one, which is what decides whether a title can be played.
    assert is_content_id(form.format(content_id)) is (form == "{}")


@pytest.mark.parametrize(
    "value",
    [
        # Spaces and line ends around an id are forgiven, and links are unwrapped.
        *(text for text in HOSTILE_IDS if text.strip() == text and not text.startswith("silo://")),
        *(f"silo://play/{text}" for text in HOSTILE_IDS if text.strip() == text),
        *(f"silo://item/{text}" for text in HOSTILE_IDS if text.strip() == text),
        "silo://series/a",
        "silo://play/a/b",
        "silo://play/a?x=1",
        "SILO://play/a",
        "silo:/play/a",
        "x silo://play/a",
    ],
)
def test_what_holds_no_id_is_refused(value: str) -> None:
    with pytest.raises(InvalidContentIdError):
        parse_content_id(value)
    assert not is_content_id(value)


def test_an_id_that_is_no_text_is_refused() -> None:
    with pytest.raises(InvalidContentIdError):
        parse_content_id(None)  # type: ignore[arg-type]
    assert not is_content_id(None)


# ----------------------------------------------------------------- the pairings


def test_pairings_are_read_back() -> None:
    options = store_launcher({"scan_interval": 10}, "tv-1", TV)
    options = store_launcher(options, "tv-2", ROKU)

    assert options == {
        "scan_interval": 10,
        "launchers": {
            "tv-1": {"entity_id": "media_player.living_room_tv"},
            "tv-2": {"entity_id": "media_player.roku", "app_id": "123456"},
        },
    }
    assert read_launchers(options) == {"tv-1": TV, "tv-2": ROKU}


def test_a_pairing_is_removed() -> None:
    both = store_launcher(store_launcher({}, "tv-1", TV), "tv-2", ROKU)

    one = store_launcher(both, "tv-1", None)
    assert read_launchers(one) == {"tv-2": ROKU}
    assert read_launchers(both) == {"tv-1": TV, "tv-2": ROKU}, "the options given were changed"
    assert store_launcher(one, "tv-2", None) == {}
    assert store_launcher({}, "tv-9", None) == {}


@pytest.mark.parametrize(
    "stored",
    [
        None,
        "x",
        ["tv-1"],
        {"tv-1": None},
        {"tv-1": "media_player.tv"},
        {"tv-1": {}},
        {"tv-1": {"entity_id": ""}},
        {"tv-1": {"entity_id": 7}},
        {"": {"entity_id": "media_player.tv"}},
    ],
)
def test_options_nobody_expects_pair_nothing(stored: object) -> None:
    assert read_launchers({"launchers": stored}) == {}


def test_an_app_id_nobody_expects_is_dropped() -> None:
    stored = {"tv-1": {"entity_id": "media_player.roku", "app_id": "a b"}}
    assert read_launchers({"launchers": stored}) == {"tv-1": Launcher("media_player.roku")}


@pytest.mark.parametrize("value", ["123456", "dev", "tvinput.hdmi1"])
def test_ids_of_roku_apps(value: str) -> None:
    assert is_app_id(value)


@pytest.mark.parametrize(
    ("platform", "expected"),
    [("tvos", True), ("Android-TV", True), ("roku", True), ("web", False), ("ios", False)],
)
def test_platforms_of_tvs(platform: str, expected: bool) -> None:
    assert is_tv(platform) is expected


def test_no_platform_is_no_tv() -> None:
    assert not is_tv(None)


HOSTS = [("one", "192.0.2.10"), ("two", "192.0.2.11"), ("three", "tv.example"), ("four", None)]


@pytest.mark.parametrize(
    ("address", "expected"),
    [
        ("192.0.2.10", "one"),
        ("::ffff:192.0.2.11", "two"),
        ("192.0.2.12", None),
        ("tv.example", None),
        ("", None),
        (None, None),
    ],
)
def test_the_tv_at_the_address_of_a_device(address: str | None, expected: str | None) -> None:
    assert suggest_host(address, HOSTS) == expected


def test_an_address_that_two_tvs_have_suggests_neither() -> None:
    assert suggest_host("192.0.2.10", [*HOSTS, ("five", "192.0.2.10")]) is None
