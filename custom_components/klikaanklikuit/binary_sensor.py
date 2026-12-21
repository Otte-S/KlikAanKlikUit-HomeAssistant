from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import IcsConfigEntry
from .api import IcsDevice
from .const import DETECTOR_ALARM_INDEX
from .coordinator import Ics2000Coordinator
from .device_classifier import CATEGORY_DETECTOR, CATEGORY_INPUT, SMOKE_DETECTOR_TYPES
from .entity import IcsEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: IcsConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    entities: list[BinarySensorEntity] = []
    for device in coordinator.client.devices:
        category = coordinator.classify(device)
        if category == CATEGORY_INPUT:
            entities.append(Ics2000BinarySensor(coordinator, device))
        elif category == CATEGORY_DETECTOR:
            entities.append(Ics2000DetectorAlarm(coordinator, device))
    async_add_entities(entities)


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


class Ics2000DetectorAlarm(IcsEntity, BinarySensorEntity):
    """Smoke or carbon monoxide alarm, as last reported by the cloud."""

    _attr_name = None

    def __init__(self, coordinator: Ics2000Coordinator, device: IcsDevice) -> None:
        super().__init__(coordinator, device, "-alarm")
        self._attr_device_class = (
            BinarySensorDeviceClass.SMOKE
            if device.device_type in SMOKE_DETECTOR_TYPES
            else BinarySensorDeviceClass.CO
        )

    @property
    def is_on(self) -> bool | None:
        if len(self.status) <= DETECTOR_ALARM_INDEX:
            return None
        value = self.status[DETECTOR_ALARM_INDEX]
        return value != 0 if isinstance(value, int) else None
