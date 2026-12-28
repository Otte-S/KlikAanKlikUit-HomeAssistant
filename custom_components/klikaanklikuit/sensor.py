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
from .api import IcsDevice
from .coordinator import Ics2000Coordinator
from .device_classifier import (
    CATEGORY_ALARM,
    CATEGORY_ALARM_ACCESSORY,
    CATEGORY_P1,
    CATEGORY_TEMP_HUMIDITY,
    classify,
)
from .entity import IcsEntity

P1_FIELDS = {
    "energy_consumed_high_tariff": (0, 1000, SensorDeviceClass.ENERGY, UnitOfEnergy.KILO_WATT_HOUR),
    "energy_consumed_low_tariff": (1, 1000, SensorDeviceClass.ENERGY, UnitOfEnergy.KILO_WATT_HOUR),
    "energy_produced_high_tariff": (2, 1000, SensorDeviceClass.ENERGY, UnitOfEnergy.KILO_WATT_HOUR),
    "energy_produced_low_tariff": (3, 1000, SensorDeviceClass.ENERGY, UnitOfEnergy.KILO_WATT_HOUR),
    "power_consumption": (4, 1, SensorDeviceClass.POWER, UnitOfPower.WATT),
    "power_production": (5, 1, SensorDeviceClass.POWER, UnitOfPower.WATT),
}

ALARM_STATES = {
    1: "disarmed",
    2: "arming_sensor_check",
    3: "walkout_time",
    4: "armed",
    5: "alarm_triggered",
}
ALARM_INFERRED_CODES = {5}


async def async_setup_entry(
    hass: HomeAssistant, entry: IcsConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    known_device_ids: set[int] = set()

    @callback
    def add_new_devices() -> None:
        entities: list[SensorEntity] = []
        for device in coordinator.client.devices:
            if device.id in known_device_ids:
                continue
            category = classify(device)
            if category == CATEGORY_TEMP_HUMIDITY:
                entities.extend(
                    Ics2000Sensor(coordinator, device, kind) for kind in ("temperature", "humidity")
                )
            elif category == CATEGORY_P1:
                entities.extend(Ics2000P1Sensor(coordinator, device, kind) for kind in P1_FIELDS)
            elif category == CATEGORY_ALARM:
                entities.append(Ics2000AlarmSensor(coordinator, device))
            elif category == CATEGORY_ALARM_ACCESSORY:
                entities.append(Ics2000AlarmAccessorySensor(coordinator, device))
            else:
                continue
            known_device_ids.add(device.id)
        if entities:
            async_add_entities(entities)

    add_new_devices()
    async_add_entities([Ics2000ConnectionSensor(coordinator)])
    entry.async_on_unload(coordinator.async_add_device_listener(add_new_devices))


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

    def __init__(self, coordinator: Ics2000Coordinator, device: IcsDevice, kind: str) -> None:
        index, divisor, device_class, unit = P1_FIELDS[kind]
        super().__init__(coordinator, device, f"-p1-{kind}")
        self._index = index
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


class Ics2000AlarmAccessorySensor(IcsEntity, SensorEntity):
    """Expose raw accessory functions until their meanings are verified."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False

    def __init__(self, coordinator: Ics2000Coordinator, device: IcsDevice) -> None:
        super().__init__(coordinator, device, "-alarm-accessory-raw-status")
        self._attr_translation_key = "alarm_accessory_raw_status"

    @property
    def native_value(self) -> str | None:
        return ",".join(str(value) for value in self.status) if self.status else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "device_type": self.device.device_type,
            "smd_info": self.device.smd_info,
            "raw_function_values": self.status,
        }


class Ics2000AlarmSensor(IcsEntity, SensorEntity):
    """Read-only alarm mode sensor; it never sends commands."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [*ALARM_STATES.values(), "unknown"]

    def __init__(self, coordinator: Ics2000Coordinator, device: IcsDevice) -> None:
        super().__init__(coordinator, device, "-alarm-state")
        self._attr_translation_key = "alarm_state"

    @property
    def native_value(self) -> str | None:
        if not self.status or not isinstance(self.status[0], int):
            return None
        return ALARM_STATES.get(self.status[0], "unknown")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        code = self.status[0] if self.status and isinstance(self.status[0], int) else None
        return {
            "state_code": code,
            "inferred_mapping": code in ALARM_INFERRED_CODES if code is not None else False,
            "raw_function_values": self.status,
        }
