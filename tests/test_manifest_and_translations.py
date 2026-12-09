"""Static integrity checks for manifest, HACS config, translations, platforms, and icons."""

from __future__ import annotations

import importlib
import json
from pathlib import Path
import re
import struct
from typing import Any

import homeassistant.generated.integration_categories as integration_categories

from custom_components.wallter import LIGHT_PLATFORMS, WATER_PLATFORMS
from custom_components.wallter.binary_sensor import WATER_BINARY_SENSOR_DESCRIPTIONS
from custom_components.wallter.button import (
    EXERCISE_VALVES_NOW_BUTTON,
    LEAK_ALARM_ACK_BUTTON,
)
from custom_components.wallter.const import ChannelType, channel_key
from custom_components.wallter.datetime import NEXT_VALVE_EXERCISE_DATETIME
from custom_components.wallter.number import (
    LIGHT_LONG_PRESS_DURATION,
    WATER_LEAK_DEBOUNCE,
    WATER_OVERRIDE_DURATION,
)
from custom_components.wallter.protocol import MAX_LIGHT_CHANNELS
from custom_components.wallter.select import (
    _OPTION_TO_INTERVAL,
    EXERCISE_INTERVAL_SELECT,
)
from custom_components.wallter.sensor import (
    COMMON_SENSOR_DESCRIPTIONS,
    LEAK_SENSOR_STATE_OPTIONS,
    WATER_EXERCISE_DIAGNOSTIC_DESCRIPTIONS,
    WATER_OVERRIDE_REMAINING_DESCRIPTION,
    WATER_STATUS_OPTIONS,
)
from custom_components.wallter.switch import OVERRIDE_MODE_SWITCH

REPO_ROOT = Path(__file__).resolve().parent.parent
COMPONENT_DIR = REPO_ROOT / "custom_components" / "wallter"
PLACEHOLDER_RE = re.compile(r"\{([a-zA-Z0-9_]+)\}")


def _key_tree(data: dict[str, Any]) -> dict[str, Any]:
    """Return nested dict shape with keys only for strict translation parity checks."""
    return {
        key: _key_tree(value) if isinstance(value, dict) else None
        for key, value in data.items()
    }


def _placeholder_tree(data: dict[str, Any]) -> dict[str, Any]:
    """Return nested dict mapping every translated string leaf to its set of placeholders."""
    result: dict[str, Any] = {}
    for key, value in data.items():
        if isinstance(value, dict):
            result[key] = _placeholder_tree(value)
        elif isinstance(value, str):
            result[key] = set(PLACEHOLDER_RE.findall(value))
        else:
            result[key] = set()
    return result


def _valid_ha_categories() -> set[str]:
    """Load official Home Assistant category slugs from generated metadata."""
    cat_file = Path(integration_categories.__file__).with_suffix(".json")
    raw = json.loads(cat_file.read_text(encoding="utf-8"))
    valid: set[str] = set()
    for category in raw:
        slug = category["slug"]
        valid.add(slug)
        for sub in category.get("subcategories", []):
            valid.add(f"{slug}.{sub['slug']}")
    return valid


def test_manifest_hacs_and_brand_dir() -> None:
    manifest = json.loads((COMPONENT_DIR / "manifest.json").read_text(encoding="utf-8"))
    keys = list(manifest.keys())
    assert keys[:2] == ["domain", "name"]
    assert keys[2:] == sorted(keys[2:])
    assert manifest["domain"] == "wallter"
    assert manifest["name"] == "Wallter"
    assert set(manifest["categories"]).issubset(_valid_ha_categories())
    assert manifest["config_flow"] is True
    assert manifest["integration_type"] == "device"
    assert manifest["iot_class"] == "local_polling"
    assert "modbus" in manifest["dependencies"]
    dhcp_matchers = manifest["dhcp"]
    assert {"macaddress": "E0DCA0*"} in dhcp_matchers
    assert {"registered_devices": True} in dhcp_matchers
    for matcher in dhcp_matchers:
        if "macaddress" in matcher:
            mac = matcher["macaddress"]
            assert re.fullmatch(r"[0-9A-F]{6}\*", mac), f"Invalid OUI matcher: {mac}"
    assert not (COMPONENT_DIR / "strings.json").exists()
    brand_dir = COMPONENT_DIR / "brand"
    assert brand_dir.is_dir()

    def _read_png_ihdr(path: Path) -> tuple[int, int, int]:
        header = path.read_bytes()[:26]
        assert header[:8] == b"\x89PNG\r\n\x1a\n", f"{path.name} is not a PNG"
        width, height, _bit_depth, color_type = struct.unpack(">IIBB", header[16:26])
        return width, height, color_type

    for prefix in ("", "dark_"):
        icon_w, icon_h, icon_ct = _read_png_ihdr(brand_dir / f"{prefix}icon.png")
        assert (icon_w, icon_h, icon_ct) == (256, 256, 6)

        icon2_w, icon2_h, icon2_ct = _read_png_ihdr(brand_dir / f"{prefix}icon@2x.png")
        assert (icon2_w, icon2_h, icon2_ct) == (512, 512, 6)

        logo_w, logo_h, logo_ct = _read_png_ihdr(brand_dir / f"{prefix}logo.png")
        assert logo_ct == 6
        assert logo_w > logo_h
        assert 128 <= min(logo_w, logo_h) <= 256

        logo2_w, logo2_h, logo2_ct = _read_png_ihdr(brand_dir / f"{prefix}logo@2x.png")
        assert logo2_ct == 6
        assert (logo2_w, logo2_h) == (logo_w * 2, logo_h * 2)
        assert 256 <= min(logo2_w, logo2_h) <= 512

    hacs = json.loads((REPO_ROOT / "hacs.json").read_text(encoding="utf-8"))
    assert hacs["name"] == "Wallter"
    assert hacs["homeassistant"] == "2026.12.0"


def test_all_platforms_importable_with_parallel_updates() -> None:
    for platform in sorted(set(LIGHT_PLATFORMS) | set(WATER_PLATFORMS)):
        mod = importlib.import_module(f"custom_components.wallter.{platform.value}")
        assert callable(getattr(mod, "async_setup_entry", None))
        assert isinstance(getattr(mod, "PARALLEL_UPDATES", None), int)


def test_translations_parity_placeholders_and_icons_coverage() -> None:
    en = json.loads(
        (COMPONENT_DIR / "translations" / "en.json").read_text(encoding="utf-8")
    )
    ru = json.loads(
        (COMPONENT_DIR / "translations" / "ru.json").read_text(encoding="utf-8")
    )
    icons = json.loads((COMPONENT_DIR / "icons.json").read_text(encoding="utf-8"))

    assert _key_tree(en) == _key_tree(ru)
    assert _placeholder_tree(en) == _placeholder_tree(ru)

    all_channel_keys = {channel_key(ch) for ch in range(1, MAX_LIGHT_CHANNELS + 1)}
    assert set(en["config"]["step"]["channels"]["data"].keys()) == all_channel_keys
    assert set(en["options"]["step"]["init"]["data"].keys()) == all_channel_keys

    sensor_keys = {
        *(d.translation_key for d in COMMON_SENSOR_DESCRIPTIONS),
        WATER_OVERRIDE_REMAINING_DESCRIPTION.translation_key,
        *(d.translation_key for d in WATER_EXERCISE_DIAGNOSTIC_DESCRIPTIONS),
        "leak_sensor_state",
        "leak_sensor_voltage",
        "water_status",
    }
    binary_keys = {
        "input",
        *(d.translation_key for d in WATER_BINARY_SENSOR_DESCRIPTIONS),
    }
    number_keys = {
        LIGHT_LONG_PRESS_DURATION.translation_key,
        WATER_LEAK_DEBOUNCE.translation_key,
        WATER_OVERRIDE_DURATION.translation_key,
        "sensor_leak_threshold",
        "sensor_disconnect_threshold",
    }
    button_keys = {
        LEAK_ALARM_ACK_BUTTON.translation_key,
        EXERCISE_VALVES_NOW_BUTTON.translation_key,
    }
    select_keys = {EXERCISE_INTERVAL_SELECT.translation_key}
    datetime_keys = {NEXT_VALVE_EXERCISE_DATETIME.translation_key}
    switch_keys = {"channel", OVERRIDE_MODE_SWITCH.translation_key}
    valve_keys = {"valve"}

    assert sensor_keys == set(en["entity"]["sensor"].keys())
    assert set(icons["entity"]["sensor"].keys()).issubset(sensor_keys)
    assert set(en["entity"]["sensor"]["water_status"]["state"].keys()) == set(
        WATER_STATUS_OPTIONS
    )
    assert set(en["entity"]["sensor"]["leak_sensor_state"]["state"].keys()) == set(
        LEAK_SENSOR_STATE_OPTIONS
    )
    assert set(en["entity"]["event"].keys()) == {"button"}
    assert set(icons["entity"]["event"].keys()) == {"button"}
    assert set(en["entity"]["fan"].keys()) == {"channel"}
    assert "fan" not in icons["entity"]
    assert set(en["entity"]["light"].keys()) == {"channel"}
    assert "light" not in icons["entity"]
    assert set(en["selector"]["channel_type"]["options"].keys()) == {
        ct.value for ct in ChannelType
    }
    assert set(en["entity"]["select"]["exercise_interval"]["state"].keys()) == set(
        _OPTION_TO_INTERVAL.keys()
    )
    assert binary_keys == set(en["entity"]["binary_sensor"].keys())
    assert set(icons["entity"]["binary_sensor"].keys()).issubset(binary_keys)
    assert "alarm_active" not in icons["entity"]["binary_sensor"]
    assert button_keys == set(en["entity"]["button"].keys())
    assert set(icons["entity"]["button"].keys()).issubset(button_keys)
    assert datetime_keys == set(en["entity"]["datetime"].keys())
    assert set(icons["entity"]["datetime"].keys()).issubset(datetime_keys)
    assert number_keys == set(en["entity"]["number"].keys())
    assert set(icons["entity"]["number"].keys()).issubset(number_keys)
    assert select_keys == set(en["entity"]["select"].keys())
    assert set(icons["entity"]["select"].keys()).issubset(select_keys)
    assert switch_keys == set(en["entity"]["switch"].keys())
    assert set(icons["entity"]["switch"].keys()).issubset(switch_keys)
    assert "channel" not in icons["entity"]["switch"]
    assert valve_keys == set(en["entity"]["valve"].keys())
    assert "valve" not in icons["entity"]
