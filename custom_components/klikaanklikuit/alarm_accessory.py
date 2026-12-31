"""Read-only Alarm accessory status fields from the KlikAanKlikUit 5.1.2 app."""

from typing import NamedTuple


class AlarmField(NamedTuple):
    slot: int
    on_value: int
    off_value: int


_ACCESSORY_ARMED = AlarmField(0, 38, 39)
ALARM_ACCESSORY_FIELDS = {
    16: {"armed": _ACCESSORY_ARMED, "battery_low": AlarmField(1, 0, 1)},
    17: {
        "armed": _ACCESSORY_ARMED,
        "contact_open": AlarmField(1, 22, 23),
        "battery_low": AlarmField(2, 0, 1),
        "connected": AlarmField(3, 1, 0),
    },
    18: {
        "armed": _ACCESSORY_ARMED,
        "motion": AlarmField(1, 22, 0),
        "tamper": AlarmField(2, 25, 0),
        "battery_low": AlarmField(3, 0, 1),
        "connected": AlarmField(4, 1, 0),
    },
    20: {
        "armed": _ACCESSORY_ARMED,
        "tamper": AlarmField(4, 25, 0),
        "battery_low": AlarmField(5, 0, 1),
        "connected": AlarmField(6, 1, 0),
    },
}


def _read_flag(status: list[object], field: AlarmField) -> bool | None:
    if len(status) <= field.slot:
        return None
    value = status[field.slot]
    if type(value) is not int:
        return None
    if value == field.on_value:
        return True
    if value == field.off_value:
        return False
    return None


def read_accessory_flag(device_type: int, status: list[object], kind: str) -> bool | None:
    """Return a flag, masking readings for accessories without known connectivity."""
    fields = ALARM_ACCESSORY_FIELDS.get(device_type, {})
    field = fields.get(kind)
    if field is None:
        return None
    if kind != "connected" and (connected := fields.get("connected")) is not None:
        if _read_flag(status, connected) is not True:
            return None
    return _read_flag(status, field)
