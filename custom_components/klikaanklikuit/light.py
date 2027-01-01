from __future__ import annotations

import math
import time
from typing import TYPE_CHECKING, Any

from homeassistant.components.light import LightEntity
from homeassistant.components.light.const import ColorMode

if TYPE_CHECKING:
    from homeassistant.components.light.const import ATTR_BRIGHTNESS
else:
    from homeassistant.components.light import ATTR_BRIGHTNESS
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import IcsConfigEntry
from .api import IcsDevice
from .coordinator import Ics2000Coordinator
from .device_classifier import (
    CATEGORY_DIMMER,
    CATEGORY_LIGHT,
    classify,
    dim_function,
    max_brightness,
    power_function,
)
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
            if device.id in known_device_ids or classify(device) not in (
                CATEGORY_LIGHT,
                CATEGORY_DIMMER,
            ):
                continue
            known_device_ids.add(device.id)
            entities.append(Ics2000Light(coordinator, device))
        if entities:
            async_add_entities(entities)

    add_new_devices()
    entry.async_on_unload(coordinator.async_add_device_listener(add_new_devices))


class Ics2000Light(IcsEntity, LightEntity):
    _attr_name = None

    def __init__(self, coordinator: Ics2000Coordinator, device: IcsDevice) -> None:
        super().__init__(coordinator, device)
        self._dimmer = classify(device) == CATEGORY_DIMMER
        self._attr_color_mode = ColorMode.BRIGHTNESS if self._dimmer else ColorMode.ONOFF
        self._attr_supported_color_modes = {self._attr_color_mode}
        self._optimistic_on: bool | None = None
        self._optimistic_brightness: int | None = None
        self._optimistic_until = 0.0

    @property
    def optimistic(self) -> bool:
        return time.monotonic() < self._optimistic_until

    @property
    def available(self) -> bool:

        return bool(self.coordinator.client.local_ip) or super().available

    @property
    def assumed_state(self) -> bool:
        return self.optimistic or not self.coordinator.last_update_success

    @property
    def is_on(self) -> bool | None:
        if self.optimistic:
            return self._optimistic_on
        index = power_function(self.device)
        return self.status[index] == 1 if len(self.status) > index else None

    @property
    def brightness(self) -> int | None:
        if not self._dimmer:
            return None
        if self.optimistic:
            return self._optimistic_brightness
        index = dim_function(self.device)
        status = self.status
        if len(status) <= index:
            return None
        value = status[index]
        if not isinstance(value, (int, float)):
            return None
        return max(0, min(255, round(value * 255 / max_brightness(self.device))))

    @callback
    def _handle_coordinator_update(self) -> None:
        if self.optimistic:
            p, b = power_function(self.device), dim_function(self.device)
            status = self.status
            on_matches = len(status) > p and (status[p] == 1) == self._optimistic_on
            brightness_value = status[b] if len(status) > b else None
            brightness_matches = self._optimistic_brightness is None or (
                isinstance(brightness_value, (int, float))
                and abs(
                    round(brightness_value * 255 / max_brightness(self.device))
                    - self._optimistic_brightness
                )
                <= math.ceil(255 / max_brightness(self.device))
            )
            if on_matches and brightness_matches:
                self._optimistic_until = 0
        super()._handle_coordinator_update()

    def _set_optimistic(self, on: bool, brightness: int | None = None) -> None:
        self._optimistic_on = on
        self._optimistic_brightness = brightness
        interval = self.coordinator.update_interval
        self._optimistic_until = (
            time.monotonic() + (interval.total_seconds() if interval else 30) + 5
        )
        self.async_write_ha_state()

    async def async_turn_on(self, **kwargs: Any) -> None:
        brightness = kwargs.get(ATTR_BRIGHTNESS)
        if brightness == 0:
            await self.async_turn_off()
            return
        if brightness is not None and self._dimmer:
            brightness = max(1, min(255, int(brightness)))
            level = max(1, round(brightness * max_brightness(self.device) / 255))
            await self.coordinator.async_command(self.device, dim_function(self.device), level)

        await self.coordinator.async_command(self.device, power_function(self.device), 1)
        self._set_optimistic(True, brightness if self._dimmer else None)
        await self.coordinator.async_request_refresh()

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_command(self.device, power_function(self.device), 0)
        self._set_optimistic(False)
        await self.coordinator.async_request_refresh()
