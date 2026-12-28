"""Every module of the integration imports under a real Home Assistant.

A name that Home Assistant does not have, or a description dataclass that
cannot be built, fails here before any behavior is tested.
"""

from __future__ import annotations

import importlib
import pkgutil

import pytest

import custom_components.silomatic as package

MODULES = sorted(module.name for module in pkgutil.iter_modules(package.__path__))


def test_the_package_has_its_modules() -> None:
    """The list is not silently empty."""
    assert {"api", "config_flow", "coordinator", "hub", "media_player"} <= set(MODULES)


@pytest.mark.parametrize("name", MODULES)
def test_module_imports(name: str) -> None:
    """Import one module of the integration."""
    importlib.import_module(f"{package.__name__}.{name}")
