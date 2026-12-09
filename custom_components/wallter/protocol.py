"""Wallter Modbus TCP v1.0 protocol definitions and typed register models."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import IntEnum, IntFlag

from modbus_connection.model import (
    Component,
    NumberField,
    discrete_input,
    flags,
    gauge,
    integer,
    uint32,
)

WALLTER_MAGIC = 0x574C  # ASCII "WL"
SUPPORTED_PROTOCOL_MAJOR = 1

MAX_LIGHT_CHANNELS = 24
MAX_WATER_VALVES = 4
MAX_WATER_SENSORS = 4

# Actuator write-on-demand holding register base addresses (FC16, int32 big-endian).
LIGHT_CHANNEL_CMD_BASE_HR = 100
WATER_VALVE_CMD_BASE_HR = 100
WATER_LEAK_ALARM_ACK_HR = 132
WATER_OVERRIDE_MODE_HR = 134

LONG_PRESS_MIN_MS = 200
LONG_PRESS_MAX_MS = 5000

LEAK_DEBOUNCE_MIN_MS = 500
LEAK_DEBOUNCE_MAX_MS = 30000
OVERRIDE_DURATION_MIN_SEC = 10
OVERRIDE_DURATION_MAX_SEC = 28800
EXERCISE_INTERVAL_MIN_HR = 0
EXERCISE_INTERVAL_MAX_HR = 2160
LEAK_THRESHOLD_MIN_V = 5.00
LEAK_THRESHOLD_MAX_V = 9.90
DISCONNECT_THRESHOLD_MIN_V = 1.00
DISCONNECT_THRESHOLD_MAX_V = 8.50


class WallterProtocolError(ValueError):
    """Base error for invalid or unsupported Wallter protocol metadata."""


class InvalidMagicError(WallterProtocolError):
    """Raised when HR 0 does not match the Wallter 0x574C signature."""

    def __init__(self, magic: int | None) -> None:
        """Initialize with the observed magic register value."""
        self.magic = magic
        formatted = f"0x{magic:04X}" if magic is not None else "None"
        super().__init__(f"Unexpected Wallter magic signature: {formatted}")


class UnsupportedProtocolError(WallterProtocolError):
    """Raised when the controller protocol major version is unsupported."""

    def __init__(self, major: int, minor: int) -> None:
        """Initialize with the decoded major and minor protocol version."""
        self.major = major
        self.minor = minor
        super().__init__(f"Unsupported Wallter protocol version v{major}.{minor}")


class UnsupportedProfileError(WallterProtocolError):
    """Raised when the controller reports an unknown profile_id."""

    def __init__(self, profile_id: int | None) -> None:
        """Initialize with the unrecognized profile identifier."""
        self.profile_id = profile_id
        super().__init__(f"Unsupported Wallter profile ID: {profile_id}")


class WallterProfile(IntEnum):
    """Wallter controller profile reported in HR 2."""

    LIGHT = 1
    WATER = 2

    @property
    def slug(self) -> str:
        """Return protocol schema profile name."""
        if self is WallterProfile.LIGHT:
            return "light_controller"
        return "water_controller"


class LightHwVariant(IntEnum):
    """Hardware variants for ``light_controller`` (HR 9)."""

    STANDALONE_20Q = 1
    MASTER_SLAVE_24Q = 2


class WaterHwVariant(IntEnum):
    """Hardware variants for ``water_controller`` (HR 10)."""

    STANDARD_4V_4S = 1


class LightCapabilities(IntFlag):
    """Feature capability bitmask for ``light_controller`` (HR 4)."""

    NONE = 0
    HAS_SLAVE_EXPANDER = 1 << 0
    HAS_LONG_PRESS = 1 << 1
    HAS_RAW_INPUT_BUTTONS = 1 << 2
    HAS_SHORT_PRESS_COUNTERS = 1 << 3


class WaterCapabilities(IntFlag):
    """Feature capability bitmask for ``water_controller`` (HR 4)."""

    NONE = 0
    HAS_ANALOG_LEAK_SENSORS = 1 << 0
    HAS_MOTORIZED_VALVES = 1 << 1
    HAS_PER_SENSOR_LATCH = 1 << 2
    HAS_OVERRIDE_MODE = 1 << 3
    HAS_VALVE_AUTO_EXERCISE = 1 << 4


class WaterSystemStatus(IntFlag):
    """Live system status flags for ``water_controller`` (HR 16)."""

    NONE = 0
    ALARM_ACTIVE = 1 << 0
    FAULT_ACTIVE = 1 << 1
    OVERRIDE_MODE = 1 << 3
    VALVE_EXERCISING = 1 << 4


class ExerciseInterval(IntEnum):
    """Supported autonomous valve anti-seize exercise cadences (HR 202, hours)."""

    OFF = 0
    WEEKLY = 168
    BIWEEKLY = 336


def _int_range(low: int, high: int, label: str) -> Callable[[int | float], int]:
    """Build a validator enforcing an inclusive integer range."""

    def _validate(value: int | float) -> int:
        coerced = round(value)
        if not low <= coerced <= high:
            raise ValueError(f"{label} {value} is outside {low}..{high}")
        return coerced

    return _validate


def _optional_voltage_range(
    low: float, high: float, label: str
) -> Callable[[int | float], float]:
    """Validate a voltage threshold that accepts ``0.0`` (disabled) or ``low..high``."""

    def _validate(value: int | float) -> float:
        coerced = round(float(value), 2)
        if coerced == 0.0 or low <= coerced <= high:
            return coerced
        raise ValueError(
            f"{label} {coerced:.2f} V must be 0.00 V (disabled) or within {low:.2f}..{high:.2f} V"
        )

    return _validate


def _threshold_gauge(
    address: int, low: float, high: float, label: str
) -> NumberField[float]:
    """Build a writable 0.01 V threshold register accepting 0.0 V or ``low..high``."""
    return gauge(
        address,
        0.01,
        signed=True,
        unit="V",
        writable=_optional_voltage_range(low, high, label),
    )


def bit_is_set(mask: int | None, index: int) -> bool | None:
    """Return whether 1-based bit ``index`` is set in ``mask`` (or ``None`` if unset)."""
    if mask is None:
        return None
    return bool(mask & (1 << (index - 1)))


def flag_names(value: IntFlag) -> list[str]:
    """Return sorted lowercase names of all known bits set in an ``IntFlag``."""
    return sorted(
        flag.name.lower()
        for flag in type(value)
        if flag.value and flag.name and flag in value
    )


def decode_protocol_version(raw: int) -> tuple[int, int]:
    """Decode ``(major, minor)`` from HR 1 ``(major << 8) | minor``."""
    return (raw >> 8) & 0xFF, raw & 0xFF


def decode_firmware_version(raw: int) -> str:
    """Decode ``MAJOR.MINOR.PATCH`` from HR 3 ``MAJOR*1000 + MINOR*10 + PATCH``."""
    major = raw // 1000
    minor = (raw % 1000) // 10
    patch = raw % 10
    return f"{major}.{minor}.{patch}"


@dataclass(frozen=True, kw_only=True)
class DeviceIdentity:
    """Validated metadata parsed from the Wallter identity header (HR 0..15)."""

    profile: WallterProfile
    protocol_major: int
    protocol_minor: int
    firmware_version: str
    capabilities: LightCapabilities | WaterCapabilities
    box_serial: int
    hw_variant_raw: int
    model_name: str
    hw_version: str
    channel_count: int = 0
    active_valves: tuple[int, ...] = ()
    active_sensors: tuple[int, ...] = ()

    @property
    def protocol_version(self) -> str:
        """Return formatted protocol version string."""
        return f"{self.protocol_major}.{self.protocol_minor}"

    @property
    def serial_number(self) -> str:
        """Return string serial number."""
        return str(self.box_serial)

    @property
    def unique_id(self) -> str:
        """Return stable config-entry unique ID."""
        return f"{self.profile.slug}_{self.box_serial}"

    @property
    def default_name(self) -> str:
        """Return default user-facing device name derived from profile and serial."""
        base = (
            "Wallter Light" if self.profile is WallterProfile.LIGHT else "Wallter Water"
        )
        return f"{base} #{self.box_serial}"

    @property
    def capability_names(self) -> list[str]:
        """Return sorted lowercase names of all known capability bits set."""
        return flag_names(self.capabilities)


# -- Common Modbus register components (FC03) ---------------------------------


class Identity(Component):
    """Common + profile identity header (HR 0..10 in one contiguous FC03 read)."""

    register_space = "holding"

    magic = integer(0, signed=False)
    protocol_version = integer(1, signed=False)
    profile_id = integer(2, signed=False)
    firmware_version = integer(3, signed=False)
    capabilities = integer(4, signed=False)
    box_serial = integer(5, signed=False)
    profile_word_8 = integer(8, signed=False)
    profile_word_9 = integer(9, signed=False)
    profile_word_10 = integer(10, signed=False)


class CommonDiagnostics(Component):
    """Common diagnostics shared by all Wallter profiles (HR 64..67)."""

    register_space = "holding"

    uptime_minutes = uint32(64, unit="min")
    boot_count = uint32(66)


# -- Profile 1: light_controller components -----------------------------------


class LightFastTelemetry(Component):
    """Light controller live long-press and relay output bitmasks (HR 18..25)."""

    register_space = "holding"

    long_press_1_16 = integer(18, signed=False)
    long_press_17_24 = integer(19, signed=False)
    output_states_1_16 = integer(24, signed=False)
    output_states_17_24 = integer(25, signed=False)


class LightButtonCounter(Component):
    """Single-channel monotonic short-press counter (HR 150..197, uint32, stride 2)."""

    register_space = "holding"

    count = uint32(150, stride=2)


class LightPhysicalInput(Component):
    """Single-channel optional raw physical wall-switch contact state (FC02 DI 0..23)."""

    pressed = discrete_input(0, stride=1)


class LightSettings(Component):
    """Configurable settings for ``light_controller`` (HR 200)."""

    register_space = "holding"

    cfg_long_press_duration = integer(
        200,
        signed=False,
        unit="ms",
        writable=_int_range(
            LONG_PRESS_MIN_MS, LONG_PRESS_MAX_MS, "long press duration"
        ),
    )


# -- Profile 2: water_controller components -----------------------------------


class WaterFastTelemetry(Component):
    """Water controller live system status, valve/sensor bitmasks, and probe voltages (HR 16..31)."""

    register_space = "holding"

    system_status = flags(16, WaterSystemStatus, signed=False)
    valve_states = integer(24, signed=False)
    leak_sensor_wet_live = integer(25, signed=False)
    leak_sensor_wet_latched = integer(26, signed=False)
    leak_sensor_wire_break = integer(27, signed=False)
    leak_sensor_1_voltage = gauge(28, 0.01, signed=True, unit="V")
    leak_sensor_2_voltage = gauge(29, 0.01, signed=True, unit="V")
    leak_sensor_3_voltage = gauge(30, 0.01, signed=True, unit="V")
    leak_sensor_4_voltage = gauge(31, 0.01, signed=True, unit="V")


class WaterDiagnostics(CommonDiagnostics):
    """Water controller common + exercise/override diagnostics (HR 64..88 in one FC03 read)."""

    register_space = "holding"

    valve_exercise_count = uint32(84)
    hours_since_exercise = uint32(
        86,
        unit="h",
        writable=_int_range(0, 999999, "hours since exercise"),
    )
    override_remaining_sec = integer(88, signed=False, unit="s")


class WaterSettings(Component):
    """Configurable timers and probe thresholds for ``water_controller`` (HR 200..219)."""

    register_space = "holding"

    cfg_leak_debounce = integer(
        200,
        signed=False,
        unit="ms",
        writable=_int_range(
            LEAK_DEBOUNCE_MIN_MS, LEAK_DEBOUNCE_MAX_MS, "leak debounce"
        ),
    )
    cfg_override_duration_sec = integer(
        201,
        signed=False,
        unit="s",
        writable=_int_range(
            OVERRIDE_DURATION_MIN_SEC, OVERRIDE_DURATION_MAX_SEC, "override duration"
        ),
    )
    cfg_exercise_interval_hr = integer(
        202,
        signed=False,
        unit="h",
        writable=_int_range(
            EXERCISE_INTERVAL_MIN_HR, EXERCISE_INTERVAL_MAX_HR, "exercise interval"
        ),
    )
    cfg_sensor_1_leak_threshold = _threshold_gauge(
        208, LEAK_THRESHOLD_MIN_V, LEAK_THRESHOLD_MAX_V, "sensor 1 leak threshold"
    )
    cfg_sensor_2_leak_threshold = _threshold_gauge(
        209, LEAK_THRESHOLD_MIN_V, LEAK_THRESHOLD_MAX_V, "sensor 2 leak threshold"
    )
    cfg_sensor_3_leak_threshold = _threshold_gauge(
        210, LEAK_THRESHOLD_MIN_V, LEAK_THRESHOLD_MAX_V, "sensor 3 leak threshold"
    )
    cfg_sensor_4_leak_threshold = _threshold_gauge(
        211, LEAK_THRESHOLD_MIN_V, LEAK_THRESHOLD_MAX_V, "sensor 4 leak threshold"
    )
    cfg_sensor_1_disconnect_threshold = _threshold_gauge(
        216,
        DISCONNECT_THRESHOLD_MIN_V,
        DISCONNECT_THRESHOLD_MAX_V,
        "sensor 1 disconnect threshold",
    )
    cfg_sensor_2_disconnect_threshold = _threshold_gauge(
        217,
        DISCONNECT_THRESHOLD_MIN_V,
        DISCONNECT_THRESHOLD_MAX_V,
        "sensor 2 disconnect threshold",
    )
    cfg_sensor_3_disconnect_threshold = _threshold_gauge(
        218,
        DISCONNECT_THRESHOLD_MIN_V,
        DISCONNECT_THRESHOLD_MAX_V,
        "sensor 3 disconnect threshold",
    )
    cfg_sensor_4_disconnect_threshold = _threshold_gauge(
        219,
        DISCONNECT_THRESHOLD_MIN_V,
        DISCONNECT_THRESHOLD_MAX_V,
        "sensor 4 disconnect threshold",
    )


_LIGHT_VARIANTS: dict[int, tuple[str, str]] = {
    LightHwVariant.STANDALONE_20Q: ("Wallter Light 20Q", "Standalone 20Q"),
    LightHwVariant.MASTER_SLAVE_24Q: ("Wallter Light 24Q", "Multi-controller 24Q"),
}
_WATER_VARIANTS: dict[int, tuple[str, str]] = {
    WaterHwVariant.STANDARD_4V_4S: ("Wallter Water 4V4S", "Standard 4V 4S"),
}


def _active_indices(mask: int, max_items: int) -> tuple[int, ...]:
    """Return 1-based indices for every set bit in ``0..max_items-1``."""
    return tuple(idx + 1 for idx in range(max_items) if mask & (1 << idx))


def parse_identity(identity: Identity) -> DeviceIdentity:
    """Validate and decode a populated ``Identity`` component into ``DeviceIdentity``."""
    if identity.magic != WALLTER_MAGIC:
        raise InvalidMagicError(identity.magic)

    if identity.protocol_version is None:
        raise UnsupportedProtocolError(0, 0)
    major, minor = decode_protocol_version(identity.protocol_version)
    if major != SUPPORTED_PROTOCOL_MAJOR:
        raise UnsupportedProtocolError(major, minor)

    try:
        profile = WallterProfile(identity.profile_id)
    except ValueError:
        raise UnsupportedProfileError(identity.profile_id) from None

    fw_version = decode_firmware_version(identity.firmware_version or 0)
    caps_raw = identity.capabilities or 0
    box_serial = identity.box_serial or 0
    if box_serial <= 0:
        raise WallterProtocolError(
            f"Invalid box_serial: {box_serial} (expected 1..65535)"
        )
    word_8 = identity.profile_word_8 or 0
    word_9 = identity.profile_word_9 or 0
    word_10 = identity.profile_word_10 or 0

    if profile is WallterProfile.LIGHT:
        if not 1 <= word_8 <= MAX_LIGHT_CHANNELS:
            raise WallterProtocolError(
                f"Invalid light_controller channel_count: {word_8} (expected 1..{MAX_LIGHT_CHANNELS})"
            )
        model_name, hw_version = _LIGHT_VARIANTS.get(
            word_9, ("Wallter Light", f"Variant {word_9}")
        )
        return DeviceIdentity(
            profile=profile,
            protocol_major=major,
            protocol_minor=minor,
            firmware_version=fw_version,
            capabilities=LightCapabilities(caps_raw),
            box_serial=box_serial,
            hw_variant_raw=word_9,
            model_name=model_name,
            hw_version=hw_version,
            channel_count=word_8,
        )

    model_name, hw_version = _WATER_VARIANTS.get(
        word_10, ("Wallter Water", f"Variant {word_10}")
    )
    return DeviceIdentity(
        profile=profile,
        protocol_major=major,
        protocol_minor=minor,
        firmware_version=fw_version,
        capabilities=WaterCapabilities(caps_raw),
        box_serial=box_serial,
        hw_variant_raw=word_10,
        model_name=model_name,
        hw_version=hw_version,
        active_valves=_active_indices(word_8, MAX_WATER_VALVES),
        active_sensors=_active_indices(word_9, MAX_WATER_SENSORS),
    )
