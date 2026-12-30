from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback

if TYPE_CHECKING:
    from homeassistant.components.binary_sensor.const import BinarySensorDeviceClass
else:
    try:
        from homeassistant.components.binary_sensor.const import BinarySensorDeviceClass
    except ImportError:
        from homeassistant.components.binary_sensor import BinarySensorDeviceClass
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import IcsConfigEntry
from .api import IcsDevice
from .coordinator import Ics2000Coordinator
from .device_classifier import CATEGORY_ALARM, CATEGORY_ALARM_ACCESSORY, CATEGORY_INPUT, classify
from .entity import IcsEntity


class AlarmField(NamedTuple):
    slot: int
    on_value: int
    off_value: int


# Read-only status fields from the KlikAanKlikUit 5.1.2 accessory models.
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
ALARM_DEVICE_CLASSES = {
    "battery_low": BinarySensorDeviceClass.BATTERY,
    "connected": BinarySensorDeviceClass.CONNECTIVITY,
    "contact_open": BinarySensorDeviceClass.OPENING,
    "motion": BinarySensorDeviceClass.MOTION,
    "tamper": BinarySensorDeviceClass.TAMPER,
}
ALARM_DIAGNOSTIC_FIELDS = {"armed", "battery_low", "connected", "tamper"}


async def async_setup_entry(
    hass: HomeAssistant, entry: IcsConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    known_device_ids: set[int] = set()

    @callback
    def add_new_devices() -> None:
        entities: list[BinarySensorEntity] = []
        devices = coordinator.client.devices
        has_alarm = any(classify(device) == CATEGORY_ALARM for device in devices)
        for device in devices:
            if device.id in known_device_ids:
                continue
            category = classify(device)
            if category == CATEGORY_INPUT:
                entities.append(Ics2000BinarySensor(coordinator, device))
            elif category == CATEGORY_ALARM_ACCESSORY and has_alarm:
                entities.extend(
                    Ics2000AlarmAccessoryBinarySensor(coordinator, device, kind)
                    for kind in ALARM_ACCESSORY_FIELDS[device.device_type]
                )
            else:
                continue
            known_device_ids.add(device.id)
        if entities:
            async_add_entities(entities)

    add_new_devices()
    entry.async_on_unload(coordinator.async_add_device_listener(add_new_devices))


class Ics2000BinarySensor(IcsEntity, BinarySensorEntity):
    _attr_name = None

    def __init__(self, coordinator: Ics2000Coordinator, device: IcsDevice) -> None:
        super().__init__(coordinator, device, "-input")
        if device.device_type == 28:
            self._attr_device_class = BinarySensorDeviceClass.OPENING
        else:
            self._attr_entity_registry_enabled_default = False

    @property
    def is_on(self) -> bool | None:
        return self.status[0] == 1 if self.status else None


class Ics2000AlarmAccessoryBinarySensor(IcsEntity, BinarySensorEntity):
    """Report an accessory status flag without sending commands."""

    def __init__(self, coordinator: Ics2000Coordinator, device: IcsDevice, kind: str) -> None:
        # Reuse the registered child device without changing its link to the Alarm Module.
        super().__init__(
            coordinator, device, f"-alarm-accessory-{kind}", device_already_registered=True
        )
        self._attr_device_class = ALARM_DEVICE_CLASSES.get(kind)
        self._attr_translation_key = f"alarm_accessory_{kind}"
        self._attr_extra_state_attributes = {"alarm_accessory_field": kind}
        if kind in ALARM_DIAGNOSTIC_FIELDS:
            self._attr_entity_category = EntityCategory.DIAGNOSTIC
        fields = ALARM_ACCESSORY_FIELDS[device.device_type]
        self._field = fields[kind]
        self._connection = fields.get("connected") if kind != "connected" else None

    @staticmethod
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

    @property
    def is_on(self) -> bool | None:
        status = self.status
        if self._connection is not None and self._read_flag(status, self._connection) is not True:
            return None
        return self._read_flag(status, self._field)
