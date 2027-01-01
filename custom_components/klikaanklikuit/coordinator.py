from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    HomeAssistantError,
    ServiceValidationError,
)
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .alarm_pin import valid_pin_verifier
from .api import (
    IcsAlarmRejected,
    IcsAlarmUnavailable,
    IcsAuthError,
    IcsClient,
    IcsDevice,
    IcsError,
    alarm_status_code,
)
from .const import (
    CONF_ALARM_PIN_HASH,
    CONF_ENABLE_ALARM_CONTROL,
    CONF_SCAN_INTERVAL,
    CONF_SLEEP,
    CONF_TRIES,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_SLEEP,
    DEFAULT_TRIES,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)
DEVICE_REFRESH_INTERVAL = timedelta(minutes=15).total_seconds()
ALARM_POLL_INTERVAL = timedelta(seconds=3)
ALARM_POLL_WINDOW_SECONDS = 180


@dataclass(slots=True)
class _AlarmWatch:
    entity_id: int
    arm: bool
    until: float
    saw_arming: bool = False


class Ics2000Coordinator(DataUpdateCoordinator[dict[int, list[object]]]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: IcsClient) -> None:
        self._normal_interval = timedelta(
            seconds=max(5, entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))
        )
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            config_entry=entry,
            update_interval=self._normal_interval,
        )
        self.client = client
        self.hub_identifier = (DOMAIN, entry.entry_id)
        self.hub_device_id = ""
        self.tries = entry.options.get(CONF_TRIES, DEFAULT_TRIES)
        self.delay = entry.options.get(CONF_SLEEP, DEFAULT_SLEEP)
        self._last_device_refresh = time.monotonic()
        self._last_full_poll = float("-inf")
        self._device_listeners: set[Callable[[], None]] = set()
        verifier = entry.options.get(CONF_ALARM_PIN_HASH)
        self.alarm_pin_verifier = (
            verifier
            if entry.options.get(CONF_ENABLE_ALARM_CONTROL) and valid_pin_verifier(verifier)
            else None
        )
        self._alarm_command_lock = asyncio.Lock()
        self._alarm_watch: _AlarmWatch | None = None

    @callback
    def async_add_device_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Listen for device inventory changes."""
        self._device_listeners.add(listener)

        @callback
        def remove_listener() -> None:
            self._device_listeners.discard(listener)

        return remove_listener

    @callback
    def _notify_device_listeners(self) -> None:
        for listener in tuple(self._device_listeners):
            listener()

    def _active_alarm_watch(self) -> _AlarmWatch | None:
        watch = self._alarm_watch
        if watch is not None and time.monotonic() >= watch.until:
            self._stop_alarm_watch()
            return None
        return watch

    def _stop_alarm_watch(self) -> None:
        self._alarm_watch = None
        self.update_interval = self._normal_interval

    def _observe_alarm(self, watch: _AlarmWatch, status: list[object]) -> None:
        if watch is not self._alarm_watch:
            return
        code = alarm_status_code(status)
        if watch.arm:
            if code in (2, 3):
                watch.saw_arming = True
            elif code in (4, 5, 6) or (code == 1 and watch.saw_arming):
                self._stop_alarm_watch()
        elif code == 1:
            self._stop_alarm_watch()

    async def _async_read_alarm(self, entity_id: int) -> list[object]:
        async with asyncio.timeout(5):
            return await self.client.async_get_alarm_status(entity_id)

    async def _async_update_data(self) -> dict[int, list[object]]:
        now = time.monotonic()
        watch = self._active_alarm_watch()
        try:
            if (
                watch is not None
                and self.data is not None
                and self.last_update_success
                and now - self._last_full_poll < self._normal_interval.total_seconds()
                and now - self._last_device_refresh < DEVICE_REFRESH_INTERVAL
            ):
                statuses = dict(self.data)
                try:
                    status = await self._async_read_alarm(watch.entity_id)
                except IcsAuthError:
                    raise
                except IcsError, TimeoutError:
                    # A failed targeted poll must not invalidate unrelated devices.
                    status = []
                if status:
                    statuses[watch.entity_id] = status
                else:
                    statuses.pop(watch.entity_id, None)
            else:
                if now - self._last_device_refresh >= DEVICE_REFRESH_INTERVAL:
                    previous_devices = self.client.devices
                    self.client.devices = await self.client.async_get_devices()
                    self._last_device_refresh = time.monotonic()
                    if self.client.devices != previous_devices:
                        self._notify_device_listeners()
                statuses = await self.client.async_get_statuses()
                self._last_full_poll = time.monotonic()
        except IcsAuthError as err:
            raise ConfigEntryAuthFailed("Account credentials rejected") from err
        except IcsError as err:
            raise UpdateFailed(str(err)) from err
        if watch is not None:
            self._observe_alarm(watch, statuses.get(watch.entity_id, []))
        return statuses

    async def async_alarm_command(self, device: IcsDevice, *, arm: bool) -> None:
        """Submit an opted-in alarm request and observe the resulting hub state."""
        if self.alarm_pin_verifier is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="alarm_control_disabled"
            )
        if not self.client.local_ip:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="alarm_lan_required"
            )
        if self._alarm_command_lock.locked():
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="alarm_command_busy"
            )
        observe = False
        try:
            async with self._alarm_command_lock:
                if arm:
                    await self._async_check_arm_ready(device.id)
                try:
                    await self.client.async_send_alarm(device.id, arm=arm)
                    observe = True
                except IcsAuthError as err:
                    raise ConfigEntryAuthFailed("Account credentials rejected") from err
                except IcsAlarmUnavailable as err:
                    raise HomeAssistantError(
                        translation_domain=DOMAIN, translation_key="alarm_lan_required"
                    ) from err
                except IcsAlarmRejected as err:
                    raise HomeAssistantError(
                        translation_domain=DOMAIN, translation_key="alarm_command_rejected"
                    ) from err
                except IcsError as err:
                    observe = True
                    raise HomeAssistantError(
                        translation_domain=DOMAIN, translation_key="alarm_command_unconfirmed"
                    ) from err
                finally:
                    if observe:
                        self._alarm_watch = _AlarmWatch(
                            device.id, arm, time.monotonic() + ALARM_POLL_WINDOW_SECONDS
                        )
                        self.update_interval = ALARM_POLL_INTERVAL
        finally:
            if observe:
                # A slow status refresh must not block a subsequent Disarm request.
                await self.async_request_refresh()

    async def _async_check_arm_ready(self, entity_id: int) -> None:
        watch = self._active_alarm_watch()
        if watch is not None and watch.arm:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="alarm_command_busy"
            )
        try:
            status = await self._async_read_alarm(entity_id)
        except IcsAuthError as err:
            raise ConfigEntryAuthFailed("Account credentials rejected") from err
        except IcsError, TimeoutError:
            status = []
        if alarm_status_code(status) != 1:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="alarm_not_disarmed"
            )

    async def async_command(self, device: IcsDevice, function: int, value: int) -> None:
        try:
            await self.client.async_send(device.id, function, value, self.tries, self.delay)
        except IcsAuthError as err:
            raise ConfigEntryAuthFailed("Account credentials rejected") from err
        except IcsError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="command_failed"
            ) from err
        finally:
            self.async_update_listeners()
