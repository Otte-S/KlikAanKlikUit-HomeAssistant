from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import IcsConfigEntry
from .device_classifier import CATEGORY_GONG, classify
from .entity import IcsEntity

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant, entry: IcsConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    known_device_ids: set[int] = set()

    @callback
    def add_new_devices() -> None:
        entities = []
        for device in coordinator.client.devices:
            if device.id in known_device_ids or classify(device) != CATEGORY_GONG:
                continue
            known_device_ids.add(device.id)
            entities.append(Ics2000GongButton(coordinator, device, "-gong"))
        if entities:
            async_add_entities(entities)

    add_new_devices()
    entry.async_on_unload(coordinator.async_add_device_listener(add_new_devices))


class Ics2000GongButton(IcsEntity, ButtonEntity):
    _attr_name = None

    @property
    def available(self) -> bool:
        return bool(self.coordinator.client.local_ip) or self.coordinator.last_update_success

    async def async_press(self) -> None:
        await self.coordinator.async_command(self.device, 0, 1)
