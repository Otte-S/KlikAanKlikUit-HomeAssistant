from __future__ import annotations

from typing import Any

from homeassistant.components.cover import CoverEntity, CoverEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import IcsConfigEntry
from .api import IcsDevice
from .const import (
    ACTUATOR_CLOSE_VALUE,
    ACTUATOR_FUNCTION,
    ACTUATOR_OPEN_VALUE,
    ACTUATOR_STOP_VALUE,
)
from .coordinator import Ics2000Coordinator
from .device_classifier import CATEGORY_COVER
from .entity import IcsEntity

COVER_SUFFIX = "-cover"


async def async_setup_entry(
    hass: HomeAssistant, entry: IcsConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(
        Ics2000Cover(coordinator, device)
        for device in coordinator.client.devices
        if coordinator.classify(device) == CATEGORY_COVER
    )


class Ics2000Cover(IcsEntity, CoverEntity):
    """Actuator module (roller shutter, screen, curtain, awning) without position feedback."""

    _attr_name = None
    _attr_assumed_state = True
    _attr_is_closed = None
    _attr_supported_features = (
        CoverEntityFeature.OPEN | CoverEntityFeature.CLOSE | CoverEntityFeature.STOP
    )

    def __init__(self, coordinator: Ics2000Coordinator, device: IcsDevice) -> None:
        super().__init__(coordinator, device, COVER_SUFFIX)
        self._last_value: int | None = None
        if str(device.id) in coordinator.inverted_actuators:
            self._open_value, self._close_value = ACTUATOR_CLOSE_VALUE, ACTUATOR_OPEN_VALUE
        else:
            self._open_value, self._close_value = ACTUATOR_OPEN_VALUE, ACTUATOR_CLOSE_VALUE

    @property
    def available(self) -> bool:
        return bool(self.coordinator.client.local_ip) or super().available

    async def _async_send(self, value: int) -> None:
        # Always a single transmission: a repeated command can stop a moving actuator.
        await self.coordinator.async_command(self.device, ACTUATOR_FUNCTION, value, tries=1)

    async def async_open_cover(self, **kwargs: Any) -> None:
        await self._async_send(self._open_value)
        self._last_value = self._open_value

    async def async_close_cover(self, **kwargs: Any) -> None:
        await self._async_send(self._close_value)
        self._last_value = self._close_value

    async def async_stop_cover(self, **kwargs: Any) -> None:
        if ACTUATOR_STOP_VALUE is not None:
            await self._async_send(ACTUATOR_STOP_VALUE)
            return
        value = self._last_value
        if value is None and len(self.status) > ACTUATOR_FUNCTION:
            value = self.status[ACTUATOR_FUNCTION]
        if value in (ACTUATOR_OPEN_VALUE, ACTUATOR_CLOSE_VALUE):
            await self._async_send(value)
