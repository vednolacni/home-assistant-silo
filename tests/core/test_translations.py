"""Texts and icons: every key the code uses has one, in both languages.

Home Assistant shows a missing text as its bare key, or not at all, and no
other test would notice. The integration's modules import Home Assistant, so
the source is read here, not run. What a check looks for in the source is said
where it is collected; a use it cannot read fails with its place instead of
being skipped.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from functools import cache
import json
from pathlib import Path
import re
import string
from typing import Any

import pytest

PACKAGE = Path(__file__).parents[2] / "custom_components" / "ha_silo"
FILES = ("translations/en.json", "translations/sl.json", "icons.json")
PLATFORMS = ("binary_sensor", "button", "calendar", "event", "media_player", "notify", "sensor")
#: Keys whose entities take their name from a profile or a device instead.
NAMED_IN_CODE = {("media_player", "session")}
#: Abort reasons that Home Assistant's own helpers return, by helper.
HELPER_ABORTS = {
    "async_set_unique_id": ("already_in_progress",),
    "_abort_if_unique_id_configured": ("already_configured",),
    "async_update_reload_and_abort": ("reauth_successful", "reconfigure_successful"),
}

type Function = ast.FunctionDef | ast.AsyncFunctionDef

# ------------------------------------------------------------------ the files


@cache
def _load(name: str) -> dict[str, Any]:
    return json.loads((PACKAGE / name).read_text(encoding="utf-8"))


def _flatten(node: Any, path: str = "") -> dict[str, Any]:
    """Map the dotted path of every leaf to its value."""
    if not isinstance(node, dict) or not node:
        return {path: node}
    leaves: dict[str, Any] = {}
    for key, value in node.items():
        leaves.update(_flatten(value, f"{path}.{key}" if path else key))
    return leaves


def _texts(name: str) -> dict[str, str]:
    """The texts of a file. ``test_the_file_is_complete`` reports all else."""
    return {key: value for key, value in _flatten(_load(name)).items() if isinstance(value, str)}


def _missing(keys: set[str]) -> list[str]:
    """Those of the dotted keys that have no English text."""
    return sorted(keys - _texts("translations/en.json").keys())


def _placeholders(text: str) -> set[str]:
    return {name for _, name, _, _ in string.Formatter().parse(text) if name is not None}


def _services() -> dict[str, Any]:
    """Read ``services.yaml``.

    The core tests have no YAML library. The file needs only mappings, lists
    of words and plain values, and those follow from the indentation.
    """
    root: dict[str, Any] = {}
    #: Indentation, container, and where that container hangs.
    stack: list[tuple[int, Any]] = [(-1, root)]
    lines = [
        line
        for line in (PACKAGE / "services.yaml").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    for index, line in enumerate(lines):
        indent, content = len(line) - len(line.lstrip()), line.strip()
        while stack[-1][0] >= indent:
            stack.pop()
        parent = stack[-1][1]
        if content.startswith("- "):
            parent.append(content[2:].strip("\"'"))
            continue
        key, colon, value = content.partition(":")
        assert colon, f"services.yaml: cannot read {content!r}"
        if value.strip():
            parent[key] = value.strip().strip("\"'")
            continue
        following = lines[index + 1].lstrip() if index + 1 < len(lines) else ""
        parent[key] = [] if following.startswith("- ") else {}
        stack.append((indent, parent[key]))
    return root


def _fields(service: dict[str, Any]) -> tuple[dict[str, Any], set[str]]:
    """Fields of an action, those inside sections included, and its sections."""
    fields: dict[str, Any] = {}
    sections: set[str] = set()
    for name, field in service.get("fields", {}).items():
        if "fields" in field:
            sections.add(name)
            fields.update(field["fields"])
        else:
            fields[name] = field
    return fields, sections


# ------------------------------------------------------------------ the source


@cache
def _tree(module: str) -> ast.Module:
    return ast.parse((PACKAGE / f"{module}.py").read_text(encoding="utf-8"))


@cache
def _constants(module: str) -> dict[str, ast.expr]:
    """Module level names of a module, with those that ``const.py`` defines."""
    found: dict[str, ast.expr] = {
        # The names the flow takes from homeassistant.const.
        "CONF_API_KEY": ast.Constant("api_key"),
        "CONF_NAME": ast.Constant("name"),
        "CONF_URL": ast.Constant("url"),
        "CONF_VERIFY_SSL": ast.Constant("verify_ssl"),
    }
    for source in dict.fromkeys(("const", module)):
        for node in _tree(source).body:
            if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
                found[node.targets[0].id] = node.value
            elif (
                isinstance(node, ast.AnnAssign)
                and isinstance(node.target, ast.Name)
                and node.value is not None
            ):
                found[node.target.id] = node.value
    return found


def _strings(module: str, node: ast.AST | None) -> list[str]:
    """Texts an expression stands for: a literal, a constant, or a group of them."""
    if isinstance(node, ast.Constant):
        return [node.value] if isinstance(node.value, str) else []
    if isinstance(node, ast.Name):
        return _strings(module, _constants(module).get(node.id))
    if isinstance(node, (ast.Tuple, ast.List)):
        return [text for item in node.elts for text in _strings(module, item)]
    if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name):
        table = _constants(module).get(node.value.id)
        if isinstance(table, ast.Dict):
            return [text for value in table.values for text in _strings(module, value)]
    return []


def _called(node: ast.AST) -> str:
    """Name of the function or method a call names, without what it belongs to."""
    if not isinstance(node, ast.Call):
        return ""
    function = node.func
    return function.attr if isinstance(function, ast.Attribute) else getattr(function, "id", "")


def _keyword(call: ast.Call, name: str) -> ast.expr | None:
    return next((item.value for item in call.keywords if item.arg == name), None)


def _functions(node: ast.AST) -> list[Function]:
    return [
        item for item in ast.walk(node) if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]


def _dict_keys(module: str, node: ast.AST | None) -> set[str] | None:
    """Keys of a dict literal; none for None; None when it is something else."""
    if node is None or (isinstance(node, ast.Constant) and node.value is None):
        return set()
    if isinstance(node, ast.Dict) and None not in node.keys:
        return {text for key in node.keys for text in _strings(module, key)}
    return None


# --------------------------------------------------------------- what is raised


def _bindings(function: Function, name: str) -> Iterator[tuple[ast.expr, dict[str, ast.expr]]]:
    """Values a function gives to a name, each with what is set in the same statement."""
    for node in ast.walk(function):
        if isinstance(node, ast.Assign):
            target, values = node.targets[0], [node.value]
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            target, values = node.target, [node.value]
        elif isinstance(node, ast.For) and isinstance(node.iter, (ast.Tuple, ast.List)):
            target, values = node.target, node.iter.elts
        else:
            continue
        for value in values:
            if isinstance(target, ast.Name):
                pairs = {target.id: value}
            elif isinstance(target, ast.Tuple) and isinstance(value, ast.Tuple):
                pairs = {
                    item.id: part
                    for item, part in zip(target.elts, value.elts, strict=False)
                    if isinstance(item, ast.Name)
                }
            else:
                continue
            if name in pairs:
                yield pairs[name], pairs


def _arguments(module: str, function: Function, name: str) -> list[ast.expr]:
    """What the callers in the same module pass for a parameter."""
    names = [item.arg for item in function.args.args]
    if name not in names:
        return []
    position = names.index(name)
    passed: list[ast.expr] = []
    for call in ast.walk(_tree(module)):
        if isinstance(call, ast.Call) and _called(call) == function.name:
            value = _keyword(call, name)
            if value is None and len(call.args) > position:
                value = call.args[position]
            if value is not None:
                passed.append(value)
    return passed


def _raised(module: str) -> Iterator[tuple[str, set[str] | None, str]]:
    """Every exception key of a module, its placeholders if known, and the place."""
    for function in _functions(_tree(module)):
        for call in ast.walk(function):
            if not isinstance(call, ast.Call) or not _keyword(call, "translation_domain"):
                continue
            place = f"{module}.py:{call.lineno}"
            key = _keyword(call, "translation_key")
            given = _keyword(call, "translation_placeholders")
            passed = _dict_keys(module, given)
            found = [(text, passed) for text in _strings(module, key)]
            if not found and isinstance(key, ast.Name):
                if isinstance(given, ast.Name):
                    # Set before the branches, unless a branch sets its own.
                    alone = [
                        value
                        for value, pairs in _bindings(function, given.id)
                        if key.id not in pairs
                    ]
                    passed = _dict_keys(module, alone[0]) if len(alone) == 1 else None
                for value, pairs in _bindings(function, key.id):
                    own = passed
                    if isinstance(given, ast.Name) and given.id in pairs:
                        own = _dict_keys(module, pairs[given.id])
                    found += [(text, own) for text in _strings(module, value)]
                for value in _arguments(module, function, key.id):
                    found += [(text, passed) for text in _strings(module, value)]
            assert found, f"{place}: this test cannot tell which translation key is raised"
            for text, names in found:
                yield text, names, place


MODULES = sorted(path.stem for path in PACKAGE.glob("*.py"))


def test_every_raised_error_has_a_text() -> None:
    used = {f"exceptions.{key}.message" for module in MODULES for key, _, _ in _raised(module)}
    assert len(used) > 20, "the exceptions of the package were not found"
    assert not _missing(used), f"errors without an English text: {_missing(used)}"


def test_errors_use_only_the_placeholders_they_are_given() -> None:
    texts = _texts("translations/en.json")
    wrong = []
    for module in MODULES:
        for key, passed, place in _raised(module):
            text = texts.get(f"exceptions.{key}.message", "")
            if passed is not None and (unknown := _placeholders(text) - passed):
                wrong.append(f"exceptions.{key}: {sorted(unknown)} is not passed at {place}")
    assert not wrong, "\n".join(wrong)


# --------------------------------------------------------------------- the flow


def _flow_steps() -> dict[str, tuple[set[str], set[str]]]:
    """Fields and description placeholders of every form, by ``<flow>.<step>``."""
    module = "config_flow"
    helpers = {item.name: item for item in _tree(module).body if isinstance(item, ast.FunctionDef)}
    steps: dict[str, tuple[set[str], set[str]]] = {}
    for flow in (item for item in _tree(module).body if isinstance(item, ast.ClassDef)):
        section = "options" if "Options" in flow.name else "config"
        for function in _functions(flow):
            shown = [node for node in ast.walk(function) if _called(node) == "async_show_form"]
            if not shown:
                continue
            sources = [function] + [
                helpers[_called(node)] for node in ast.walk(function) if _called(node) in helpers
            ]
            fields = {
                text
                for source in sources
                for node in ast.walk(source)
                if _called(node) in ("Required", "Optional")
                for text in _strings(module, node.args[0])
            }
            for call in shown:
                names = _strings(module, _keyword(call, "step_id"))
                assert names, f"config_flow.py:{call.lineno}: this test cannot tell the step"
                passed = _dict_keys(module, _keyword(call, "description_placeholders"))
                steps[f"{section}.step.{names[0]}"] = fields, passed or set()
    return steps


def _options_flow() -> ast.ClassDef:
    return next(
        item
        for item in _tree("config_flow").body
        if isinstance(item, ast.ClassDef) and "Options" in item.name
    )


def _flow_errors(part: ast.AST | None = None) -> set[str]:
    """Error keys: what is put into ``errors`` and what the helpers return for it."""
    module = "config_flow"
    found: set[str] = set()
    for function in _functions(part or _tree(module)):
        returns_key = function.returns and "str | None" in ast.unparse(function.returns)
        for node in ast.walk(function):
            values: list[ast.expr] = []
            if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Subscript):
                target = node.targets[0].value
                if isinstance(target, ast.Name) and target.id == "errors":
                    values = [node.value]
            elif isinstance(node, ast.Return) and returns_key:
                # Either the key alone, or a result and the key.
                pair = isinstance(node.value, ast.Tuple)
                values = node.value.elts[1:] if pair else [node.value]
            for value in values:
                parts = value.values if isinstance(value, ast.BoolOp) else [value]
                found.update(part.value for part in parts if isinstance(part, ast.Constant))
    return {key for key in found if isinstance(key, str)}


def _flow_aborts(part: ast.AST | None = None) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(part or _tree("config_flow")):
        found.update(HELPER_ABORTS.get(_called(node), ()))
        if _called(node) == "async_abort":
            found.update(_strings("config_flow", _keyword(node, "reason")))
    return found


def test_every_form_has_its_texts() -> None:
    steps = _flow_steps()
    assert {"config.step.user", "options.step.general", "options.step.tv"} <= steps.keys()
    used = {f"{step}.{part}" for step in steps for part in ("title", "description")}
    used |= {
        f"{step}.{part}.{field}"
        for step, (fields, _) in steps.items()
        for field in fields
        for part in ("data", "data_description")
    }
    assert not _missing(used), f"forms without an English text: {_missing(used)}"


def test_forms_use_only_the_placeholders_they_are_given() -> None:
    texts = _texts("translations/en.json")
    wrong = [
        f"{key}: {sorted(unknown)} is not passed"
        for step, (_, passed) in _flow_steps().items()
        for key, text in texts.items()
        if key.startswith(f"{step}.") and (unknown := _placeholders(text) - passed)
    ]
    assert not wrong, "\n".join(wrong)


def test_every_result_of_the_flow_has_a_text() -> None:
    options = _options_flow()
    own = _flow_errors(options), _flow_aborts(options)
    others = [item for item in _tree("config_flow").body if item is not options]
    errors = {key for part in others for key in _flow_errors(part)}
    aborts = {key for part in others for key in _flow_aborts(part)}
    assert "invalid_auth" in errors
    assert "already_configured" in aborts
    assert "invalid_launcher" in own[0]
    assert "no_devices" in own[1]
    used = {f"config.error.{key}" for key in errors} | {f"config.abort.{key}" for key in aborts}
    used |= {f"options.error.{key}" for key in own[0]} | {f"options.abort.{key}" for key in own[1]}
    assert not _missing(used), f"flow results without an English text: {_missing(used)}"


def test_every_menu_entry_has_a_text_and_a_step() -> None:
    options = _options_flow()
    steps = {function.name for function in _functions(options)}
    menus = [node for node in ast.walk(options) if _called(node) == "async_show_menu"]
    assert menus, "the menu of the options was not found"
    for menu in menus:
        (step,) = _strings("config_flow", _keyword(menu, "step_id"))
        entries = _strings("config_flow", _keyword(menu, "menu_options"))
        assert entries
        assert {f"async_step_{entry}" for entry in entries} <= steps
        used = {f"options.step.{step}.menu_options.{entry}" for entry in entries}
        used |= {f"options.step.{step}.{part}" for part in ("title", "description")}
        assert not _missing(used), f"a menu without an English text: {_missing(used)}"


def test_the_first_step_names_the_scopes_of_a_monitoring_key() -> None:
    """The first form cannot be given the list, so its text repeats it."""
    scopes = _strings("const", ast.Name("MONITOR_KEY_SCOPES"))
    label = _strings("const", ast.Name("MONITOR_KEY_LABEL"))
    assert scopes
    assert label
    for name in FILES[:2]:
        steps = _load(name)["config"]["step"]
        for scope in scopes:
            assert f"`{scope}`" in steps["user"]["description"], f"{name}: {scope} is not named"
        created = steps["monitor_key"]["data_description"]["create_monitor_key"]
        assert label[0] in created, f"{name}: the created key is called {label[0]}"


# ----------------------------------------------------------------- the entities


def _entities() -> dict[tuple[str, str], set[str]]:
    """Name placeholders of every entity key, by platform and key.

    A key comes from an entity description, from ``_attr_translation_key`` or
    from the call that builds the entity.
    """
    found: dict[tuple[str, str], set[str]] = {}
    for platform in PLATFORMS:
        for node in ast.walk(_tree(platform)):
            if _called(node).endswith("EntityDescription"):
                for key in _strings(platform, _keyword(node, "key")):
                    found.setdefault((platform, key), set())
            elif _called(node) == "SiloEvent":
                for key in _strings(platform, node.args[1]):
                    found.setdefault((platform, key), set())
            elif isinstance(node, ast.ClassDef):
                keys: list[str] = []
                passed: set[str] = set()
                for item in ast.walk(node):
                    if isinstance(item, ast.Assign):
                        target = item.targets[0]
                        name = getattr(target, "attr", getattr(target, "id", ""))
                        if name == "_attr_translation_key":
                            keys += _strings(platform, item.value)
                        elif name == "_attr_translation_placeholders":
                            passed |= _dict_keys(platform, item.value) or set()
                    elif _called(item) == "__init__" and len(item.args) == 4:
                        # HaSiloEntity(coordinator, entry, key, platform)
                        keys += _strings(platform, item.args[2])
                for key in keys:
                    found[platform, key] = passed
    return found


def _event_types() -> dict[str, list[str]]:
    """Event types of every event entity."""
    return {
        _strings("event", node.args[1])[0]: _strings("event", node.args[2])
        for node in ast.walk(_tree("event"))
        if _called(node) == "SiloEvent"
    }


def test_every_entity_has_a_name() -> None:
    entities = _entities()
    assert {platform for platform, _ in entities} == set(PLATFORMS), "a platform was not read"
    used = {
        f"entity.{platform}.{key}.name"
        for platform, key in entities
        if (platform, key) not in NAMED_IN_CODE
    }
    assert not _missing(used), f"entities without an English name: {_missing(used)}"


def test_entity_names_use_the_placeholders_they_are_given() -> None:
    """All of them: a name without its placeholder is the same for every entity."""
    texts = _texts("translations/en.json")
    for (platform, key), passed in _entities().items():
        path = f"entity.{platform}.{key}.name"
        if path in texts:
            assert _placeholders(texts[path]) == passed, f"{path}: the code passes {sorted(passed)}"


def test_every_event_type_has_a_text() -> None:
    types = _event_types()
    assert all(types.values()), f"the event types were not read: {types}"
    used = {
        f"entity.event.{key}.state_attributes.event_type.state.{event_type}"
        for key, names in types.items()
        for event_type in names
    }
    assert not _missing(used), f"event types without an English text: {_missing(used)}"


def test_every_reason_for_a_conversion_has_a_text() -> None:
    """Exactly those that the player tells, or Home Assistant shows the bare word."""
    reasons = _strings("models", _constants("models")["ADAPTATION_REASONS"])
    assert len(reasons) > 10, "the reasons were not read"
    attributes = _load("translations/en.json")["entity"]["media_player"]["session"][
        "state_attributes"
    ]
    assert list(attributes["play_method_reasons"]["state"]) == reasons


# ------------------------------------------------------------------ the actions


def test_every_action_and_field_has_its_texts() -> None:
    services = _services()
    registered = {
        value.value
        for name, value in _constants("const").items()
        if name.startswith("SERVICE_") and isinstance(value, ast.Constant)
    }
    assert registered == services.keys(), "services.yaml and const.py name different actions"
    used: set[str] = set()
    for name, service in services.items():
        fields, sections = _fields(service)
        parts = [f"services.{name}"]
        parts += [f"services.{name}.fields.{field}" for field in fields]
        used |= {f"{part}.{text}" for part in parts for text in ("name", "description")}
        used |= {f"services.{name}.sections.{section}.name" for section in sections}
    assert not _missing(used), f"actions without an English text: {_missing(used)}"


def test_every_selector_option_has_a_text() -> None:
    used: set[str] = set()
    for service in _services().values():
        for field in _fields(service)[0].values():
            for selector in field.get("selector", {}).values():
                if isinstance(selector, dict) and "translation_key" in selector:
                    key = f"selector.{selector['translation_key']}.options"
                    used |= {f"{key}.{option}" for option in selector["options"]}
    assert used, "no translated selector was found in services.yaml"
    assert not _missing(used), f"options without an English text: {_missing(used)}"


# ------------------------------------------------------------ the files as such


@pytest.mark.parametrize("name", FILES)
def test_the_file_is_complete(name: str) -> None:
    for key, value in _flatten(_load(name)).items():
        assert isinstance(value, str), f"{name}: {key} is not a text"
        assert value.strip(), f"{name}: {key} is empty"


def test_both_languages_have_the_same_keys() -> None:
    english, slovenian = (_flatten(_load(name)).keys() for name in FILES[:2])
    assert not english - slovenian, f"not in sl.json: {sorted(english - slovenian)}"
    assert not slovenian - english, f"not in en.json: {sorted(slovenian - english)}"


def test_both_languages_use_the_same_placeholders() -> None:
    """Home Assistant drops a translation whose placeholders differ from English."""
    english, slovenian = (_texts(name) for name in FILES[:2])
    wrong = [
        key
        for key in english.keys() & slovenian.keys()
        if _placeholders(english[key]) != _placeholders(slovenian[key])
    ]
    assert not wrong, f"other placeholders in sl.json than in en.json: {sorted(wrong)}"


@pytest.mark.parametrize("name", FILES[:2])
def test_texts_are_what_home_assistant_accepts(name: str) -> None:
    """The rules of its validator that a text breaks most easily."""
    for key, text in _texts(name).items():
        assert text == text.strip(), f"{name}: {key} starts or ends with a space"
        assert not re.search(r"<[a-z]", text, re.IGNORECASE), f"{name}: {key} contains HTML"
        assert not re.search(r"\w://|www\.", text), f"{name}: {key} contains a URL"
        assert not re.search(r"'\{\w+\}'", text), f"{name}: {key} quotes a placeholder with '"
        if ".state." in key or ".state_attributes." in key:
            assert not _placeholders(text), f"{name}: {key} may not have placeholders"
    for flow in ("config", "options"):
        for step, texts in _load(name)[flow]["step"].items():
            extra = texts.get("data_description", {}).keys() - texts.get("data", {}).keys()
            assert not extra, (
                f"{name}: {flow}.step.{step} describes fields without a label: {extra}"
            )


# -------------------------------------------------------------------- the icons


def test_icons_belong_to_something() -> None:
    icons = _load("icons.json")
    entities = {
        (platform, key) for platform, keys in icons.get("entity", {}).items() for key in keys
    }
    unknown = sorted(".".join(entity) for entity in entities - _entities().keys())
    assert not unknown, f"icons.json names entities that do not exist: {unknown}"
    actions = sorted(icons.get("services", {}).keys() - _services().keys())
    assert not actions, f"icons.json names actions that do not exist: {actions}"


def test_icon_names_are_well_formed() -> None:
    for key, icon in _texts("icons.json").items():
        assert re.fullmatch(r"mdi:[a-z0-9]+(-[a-z0-9]+)*", icon), f"{key}: {icon!r} is no icon"


def test_state_icons_differ_from_the_default() -> None:
    """The validator refuses an icon for a state that repeats the default."""

    def check(node: dict[str, Any], path: str) -> None:
        for state, icon in node.get("state", {}).items():
            assert icon != node.get("default"), f"{path}.state.{state} repeats the default icon"
        for name, attribute in node.get("state_attributes", {}).items():
            check(attribute, f"{path}.state_attributes.{name}")

    for platform, keys in _load("icons.json").get("entity", {}).items():
        for key, node in keys.items():
            check(node, f"entity.{platform}.{key}")
