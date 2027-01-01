"""Opt-in arm and disarm controls for the ICS-2000 Alarm Module."""

from __future__ import annotations

from homeassistant.components import persistent_notification
from homeassistant.components.alarm_control_panel import AlarmControlPanelEntity
from homeassistant.components.alarm_control_panel.const import (
    AlarmControlPanelEntityFeature,
    AlarmControlPanelState,
    CodeFormat,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import IcsConfigEntry
from .alarm_pin import verify_alarm_pin
from .api import IcsDevice, alarm_status_code
from .const import CONF_ALARM_PIN_HASH, CONF_ENABLE_ALARM_CONTROL, DOMAIN
from .coordinator import Ics2000Coordinator
from .device_classifier import CATEGORY_ALARM, classify
from .entity import IcsEntity

# Arming error (5) deliberately remains unknown, not disarmed.
PANEL_STATES = {
    1: AlarmControlPanelState.DISARMED,
    2: AlarmControlPanelState.ARMING,
    3: AlarmControlPanelState.ARMING,
    4: AlarmControlPanelState.ARMED_AWAY,
    6: AlarmControlPanelState.TRIGGERED,
}
PARALLEL_UPDATES = 0  # The coordinator rejects overlapping commands instead of queuing them.


async def async_setup_entry(
    hass: HomeAssistant, entry: IcsConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    if coordinator.alarm_pin_verifier is None:
        return
    known_device_ids: set[int] = set()

    @callback
    def add_new_devices() -> None:
        entities: list[AlarmControlPanelEntity] = []
        for device in coordinator.client.devices:
            if device.id not in known_device_ids and classify(device) == CATEGORY_ALARM:
                known_device_ids.add(device.id)
                entities.append(Ics2000AlarmControlPanel(coordinator, device))
        if entities:
            async_add_entities(entities)

    add_new_devices()
    entry.async_on_unload(coordinator.async_add_device_listener(add_new_devices))


class Ics2000AlarmControlPanel(IcsEntity, AlarmControlPanelEntity):
    """Report observed states without making optimistic state changes."""

    _attr_code_arm_required = True
    _attr_code_format = CodeFormat.NUMBER
    _attr_supported_features = AlarmControlPanelEntityFeature.ARM_AWAY
    _attr_translation_key = "alarm_control"

    def __init__(self, coordinator: Ics2000Coordinator, device: IcsDevice) -> None:
        super().__init__(coordinator, device, "-alarm-control", device_already_registered=True)
        self._arming_error_seen = alarm_status_code(self.status) == 5

    @property
    def available(self) -> bool:
        return bool(self.coordinator.client.local_ip) and super().available

    @property
    def alarm_state(self) -> AlarmControlPanelState | None:
        code = alarm_status_code(self.status)
        return PANEL_STATES.get(code) if code is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, int | bool | None]:
        code = alarm_status_code(self.status)
        return {
            "state_code": code,
            "arming_error": True if code == 5 else False if code in PANEL_STATES else None,
        }

    @callback
    def _handle_coordinator_update(self) -> None:
        code = alarm_status_code(self.status) if self.coordinator.last_update_success else None
        if code == 5 and not self._arming_error_seen:
            self._arming_error_seen = True
            persistent_notification.async_create(
                self.hass,
                "The hub reported an arming error. Check the KlikAanKlikUit app for details.",
                title="KlikAanKlikUit: alarm failed to arm",
                notification_id=f"{self.entity_id}_arming_error",
            )
        elif code in PANEL_STATES:
            # Missing/unknown data should not cause a second alert for the same failure.
            self._arming_error_seen = False
        super()._handle_coordinator_update()

    async def _async_check_pin(self, code: str | None) -> None:
        verifier = self.coordinator.alarm_pin_verifier
        valid = await self.hass.async_add_executor_job(verify_alarm_pin, code, verifier)
        entry = self.hass.config_entries.async_get_entry(self.coordinator.hub_identifier[1])
        if (
            not valid
            or entry is None
            or not entry.options.get(CONF_ENABLE_ALARM_CONTROL)
            or entry.options.get(CONF_ALARM_PIN_HASH) != verifier
        ):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="invalid_alarm_pin"
            )

    async def async_alarm_arm_away(self, code: str | None = None) -> None:
        await self._async_check_pin(code)
        await self.coordinator.async_alarm_command(self.device, arm=True)

    async def async_alarm_disarm(self, code: str | None = None) -> None:
        await self._async_check_pin(code)
        await self.coordinator.async_alarm_command(self.device, arm=False)
