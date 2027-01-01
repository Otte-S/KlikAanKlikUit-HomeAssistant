from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfEnergy,
    UnitOfPower,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import IcsConfigEntry
from .alarm_accessory import ALARM_ACCESSORY_FIELDS, read_accessory_flag
from .api import IcsDevice, alarm_status_code
from .const import CONF_SWAP_P1_TARIFFS
from .coordinator import Ics2000Coordinator
from .device_classifier import (
    CATEGORY_ALARM,
    CATEGORY_P1,
    CATEGORY_TEMP_HUMIDITY,
    classify,
)
from .entity import IcsEntity

PARALLEL_UPDATES = 0  # Reads are centralized by the coordinator.

P1_FIELDS = {
    "energy_consumed_high_tariff": (1, 1000, SensorDeviceClass.ENERGY, UnitOfEnergy.KILO_WATT_HOUR),
    "energy_consumed_low_tariff": (0, 1000, SensorDeviceClass.ENERGY, UnitOfEnergy.KILO_WATT_HOUR),
    "energy_produced_high_tariff": (3, 1000, SensorDeviceClass.ENERGY, UnitOfEnergy.KILO_WATT_HOUR),
    "energy_produced_low_tariff": (2, 1000, SensorDeviceClass.ENERGY, UnitOfEnergy.KILO_WATT_HOUR),
    "power_consumption": (4, 1, SensorDeviceClass.POWER, UnitOfPower.WATT),
    "power_production": (5, 1, SensorDeviceClass.POWER, UnitOfPower.WATT),
}
P1_SWAPPED_TARIFF_INDICES = {0: 1, 1: 0, 2: 3, 3: 2}

ALARM_STATES = {
    1: "disarmed",
    2: "arming_sensor_check",
    3: "walkout_time",
    4: "armed",
    5: "arm_error",
    6: "alarm_triggered",
}
ALARM_LIVE_OBSERVED_CODES = {1, 2, 3, 4}


async def async_setup_entry(
    hass: HomeAssistant, entry: IcsConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    known_device_ids: set[int] = set()
    summary_device_ids: set[int] = set()
    swap_p1_tariffs = entry.options.get(CONF_SWAP_P1_TARIFFS, False)

    @callback
    def add_new_devices() -> None:
        entities: list[SensorEntity] = []
        alarm = _accessory_parent(coordinator)
        if alarm is not None and alarm.id not in summary_device_ids:
            summary_device_ids.add(alarm.id)
            entities.append(Ics2000AlarmAccessorySummary(coordinator, alarm))
        for device in coordinator.client.devices:
            if device.id in known_device_ids:
                continue
            category = classify(device)
            if category == CATEGORY_TEMP_HUMIDITY:
                entities.extend(
                    Ics2000Sensor(coordinator, device, kind) for kind in ("temperature", "humidity")
                )
            elif category == CATEGORY_P1:
                entities.extend(
                    Ics2000P1Sensor(coordinator, device, kind, swap_tariffs=swap_p1_tariffs)
                    for kind in P1_FIELDS
                )
            elif category == CATEGORY_ALARM:
                entities.append(Ics2000AlarmSensor(coordinator, device))
            else:
                continue
            known_device_ids.add(device.id)
        if entities:
            async_add_entities(entities)

    add_new_devices()
    async_add_entities([Ics2000ConnectionSensor(coordinator)])
    entry.async_on_unload(coordinator.async_add_device_listener(add_new_devices))


def _accessory_parent(coordinator: Ics2000Coordinator) -> IcsDevice | None:
    # Match the module used as the accessory parent in async_setup_entry.
    return next((d for d in coordinator.client.devices if classify(d) == CATEGORY_ALARM), None)


class Ics2000AlarmAccessorySummary(IcsEntity, SensorEntity):
    """Show a quick overview that can be added to a dashboard as a native entity."""

    _attr_translation_key = "alarm_accessory_summary"

    def __init__(self, coordinator: Ics2000Coordinator, device: IcsDevice) -> None:
        super().__init__(
            coordinator, device, "-alarm-accessory-summary", device_already_registered=True
        )

    @property
    def available(self) -> bool:
        alarm = _accessory_parent(self.coordinator)
        return alarm is not None and alarm.id == self.device.id and super().available

    def _counts(self) -> dict[str, int]:
        counts = dict.fromkeys(
            (
                "accessories",
                "online",
                "offline",
                "connection_unknown",
                "connection_not_reported",
                "low_battery",
                "battery_unknown",
            ),
            0,
        )
        statuses = self.coordinator.data or {}
        for device in self.coordinator.client.devices:
            fields = ALARM_ACCESSORY_FIELDS.get(device.device_type)
            if fields is None:
                continue
            counts["accessories"] += 1
            status = statuses.get(device.id, [])
            if "connected" in fields:
                connected = read_accessory_flag(device.device_type, status, "connected")
                counts[
                    "online"
                    if connected is True
                    else "offline"
                    if connected is False
                    else "connection_unknown"
                ] += 1
            else:
                counts["connection_not_reported"] += 1
            battery = read_accessory_flag(device.device_type, status, "battery_low")
            if battery is True:
                counts["low_battery"] += 1
            elif battery is None:
                counts["battery_unknown"] += 1
        return counts

    @property
    def native_value(self) -> str:
        counts = self._counts()
        if not counts["accessories"]:
            return "No accessories"
        parts = [
            f"{counts['online']} online",
            f"{counts['offline']} offline",
            f"{counts['low_battery']} reported low battery",
        ]
        unreported = counts["connection_unknown"] + counts["connection_not_reported"]
        if unreported:
            parts.append(f"{unreported} without connection status")
        return " · ".join(parts)

    @property
    def extra_state_attributes(self) -> dict[str, int]:
        return self._counts()


class Ics2000ConnectionSensor(CoordinatorEntity[Ics2000Coordinator], SensorEntity):
    """Show the preferred route and the last command transport attempt."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_has_entity_name = True
    _attr_options = ["local_udp_preferred", "cloud_only"]
    _attr_translation_key = "command_route"

    def __init__(self, coordinator: Ics2000Coordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"klikaanklikuit-{coordinator.client.mac}-command-route"
        self._attr_device_info = DeviceInfo(identifiers={coordinator.hub_identifier})

    @property
    def available(self) -> bool:
        return True

    @property
    def native_value(self) -> str:
        return "local_udp_preferred" if self.coordinator.client.local_ip else "cloud_only"

    @property
    def extra_state_attributes(self) -> dict[str, bool | str]:
        return {
            "local_ip_configured": bool(self.coordinator.client.local_ip),
            "last_command_transport": self.coordinator.client.last_command_transport or "not_used",
        }


class Ics2000Sensor(IcsEntity, SensorEntity):
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: Ics2000Coordinator, device: IcsDevice, kind: str) -> None:
        super().__init__(coordinator, device, f"-{kind}")
        self._attr_translation_key = kind
        self._index = 4 if kind == "temperature" else 11
        self._attr_device_class = (
            SensorDeviceClass.TEMPERATURE if kind == "temperature" else SensorDeviceClass.HUMIDITY
        )
        self._attr_native_unit_of_measurement = (
            UnitOfTemperature.CELSIUS if kind == "temperature" else PERCENTAGE
        )

    @property
    def available(self) -> bool:
        return super().available and self.native_value is not None

    @property
    def native_value(self) -> float | None:
        status = self.status
        if len(status) <= self._index:
            return None
        raw_value = status[self._index]
        if not isinstance(raw_value, (int, float)):
            return None
        value = round(raw_value / 100, 2)
        if self._index == 11 and not 0 <= value <= 100:
            return None
        return value


class Ics2000P1Sensor(IcsEntity, SensorEntity):
    """P1 tariff counter or live power measurement."""

    def __init__(
        self, coordinator: Ics2000Coordinator, device: IcsDevice, kind: str, *, swap_tariffs: bool
    ) -> None:
        index, divisor, device_class, unit = P1_FIELDS[kind]
        super().__init__(coordinator, device, f"-p1-{kind}")
        self._index = P1_SWAPPED_TARIFF_INDICES.get(index, index) if swap_tariffs else index
        self._divisor = divisor
        self._attr_translation_key = f"p1_{kind}"
        self._attr_device_class = device_class
        self._attr_native_unit_of_measurement = unit
        self._attr_state_class = (
            SensorStateClass.TOTAL_INCREASING
            if device_class == SensorDeviceClass.ENERGY
            else SensorStateClass.MEASUREMENT
        )
        if device_class == SensorDeviceClass.ENERGY:
            self._attr_suggested_display_precision = 3

    @property
    def available(self) -> bool:
        return super().available and self.native_value is not None

    @property
    def native_value(self) -> float | None:
        status = self.status
        if len(status) <= self._index:
            return None
        raw_value = status[self._index]
        if not isinstance(raw_value, (int, float)):
            return None
        return raw_value / self._divisor

    @property
    def extra_state_attributes(self) -> dict[str, int]:
        return {"function_index": self._index}


class Ics2000AlarmSensor(IcsEntity, SensorEntity):
    """Read-only alarm mode sensor; it never sends commands."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [*ALARM_STATES.values(), "unknown"]

    def __init__(self, coordinator: Ics2000Coordinator, device: IcsDevice) -> None:
        super().__init__(coordinator, device, "-alarm-state")
        self._attr_translation_key = "alarm_state"

    @property
    def _state_code(self) -> int | None:
        return alarm_status_code(self.status)

    @property
    def native_value(self) -> str | None:
        code = self._state_code
        return ALARM_STATES.get(code, "unknown") if code is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        code = self._state_code
        return {
            "state_code": code,
            "inferred_mapping": False,
            "observed_live": code in ALARM_LIVE_OBSERVED_CODES,
            "raw_function_values": self.status,
        }
