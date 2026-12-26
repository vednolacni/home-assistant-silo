"""Shared setup for the tests that run inside Home Assistant.

Two test packages supply the same fixtures: the official
``pytest-homeassistant`` (Home Assistant 2026.11 and newer) and the community
plugin it replaced, which the job for the oldest supported release still uses.
Import the helpers from here so a test works with either:

    from tests.ha.conftest import MockConfigEntry

``custom_components`` is imported here, before any fixture runs. The older
plugin later puts a package of the same name on the path, and the one imported
first is the one Home Assistant searches for integrations.
"""

from __future__ import annotations

import pytest

import custom_components  # noqa: F401

try:
    from pytest_homeassistant.common import MockConfigEntry
except ImportError:  # the oldest supported Home Assistant
    from pytest_homeassistant_custom_component.common import MockConfigEntry

__all__ = ["MockConfigEntry"]


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Let Home Assistant load integrations from ``custom_components``.

    The official package does this by itself; the older plugin needs its
    fixture requested, and requesting it is harmless with the official one.
    """
