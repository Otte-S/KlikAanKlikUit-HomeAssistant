from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_EMAIL, CONF_MAC, CONF_PASSWORD, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .alarm_pin import hash_alarm_pin, valid_pin_verifier
from .api import IcsAuthError, IcsClient, IcsError, normalize_mac
from .const import (
    CONF_ALARM_PIN,
    CONF_ALARM_PIN_HASH,
    CONF_DISCOVERED_IP,
    CONF_ENABLE_ALARM_CONTROL,
    CONF_LOCAL_IP,
    DOMAIN,
    MANUFACTURER,
    MODEL_HUB,
    valid_alarm_pin,
)
from .coordinator import Ics2000Coordinator
from .device_classifier import (
    ALARM_ACCESSORY_MODEL_NAMES,
    CATEGORY_ALARM,
    CATEGORY_ALARM_ACCESSORY,
    classify,
)

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [
    Platform.LIGHT,
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.ALARM_CONTROL_PANEL,
]
type IcsConfigEntry = ConfigEntry[Ics2000Coordinator]


async def async_setup_entry(hass: HomeAssistant, entry: IcsConfigEntry) -> bool:

    manual_ip = entry.options.get(CONF_LOCAL_IP, entry.data.get(CONF_LOCAL_IP, ""))
    local_ip = manual_ip or entry.data.get(CONF_DISCOVERED_IP, "")
    client = IcsClient(
        async_get_clientsession(hass),
        entry.data[CONF_MAC],
        entry.data[CONF_EMAIL],
        entry.data[CONF_PASSWORD],
        local_ip,
    )
    try:
        await client.async_login()
        await client.async_get_devices()
        await client.async_discover()
    except IcsAuthError as err:
        raise ConfigEntryAuthFailed("Check the hub account credentials") from err
    except IcsError as err:
        raise ConfigEntryNotReady(str(err)) from err

    coordinator = Ics2000Coordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    hub_device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={coordinator.hub_identifier},
        manufacturer=MANUFACTURER,
        model=MODEL_HUB,
        name="KlikAanKlikUit hub",
    )
    coordinator.hub_device_id = hub_device.id
    device_registry = dr.async_get(hass)

    @callback
    def register_alarm_accessory_devices() -> None:
        alarm_module = next(
            (device for device in client.devices if classify(device) == CATEGORY_ALARM), None
        )
        if alarm_module is None:
            return
        alarm_device = device_registry.async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, f"{client.mac}-{alarm_module.id}")},
            manufacturer=MANUFACTURER,
            model=f"ICS-2000 type {alarm_module.device_type}",
            name=alarm_module.name,
            via_device_id=hub_device.id,
        )
        for device in client.devices:
            if classify(device) != CATEGORY_ALARM_ACCESSORY:
                continue
            device_registry.async_get_or_create(
                config_entry_id=entry.entry_id,
                identifiers={(DOMAIN, f"{client.mac}-{device.id}")},
                manufacturer=MANUFACTURER,
                model=f"ICS-2000 {ALARM_ACCESSORY_MODEL_NAMES[device.device_type]}",
                name=device.name,
                via_device_id=alarm_device.id,
            )

    register_alarm_accessory_devices()
    entry.async_on_unload(coordinator.async_add_device_listener(register_alarm_accessory_devices))
    for device in client.devices:
        if classify(device) is None:
            _LOGGER.warning(
                "Unsupported ICS-2000 device type %s (device %s); see diagnostics",
                device.device_type,
                device.id,
            )
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(async_update_options))
    return True


async def async_update_options(hass: HomeAssistant, entry: IcsConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: IcsConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: IcsConfigEntry, device_entry: dr.DeviceEntry
) -> bool:
    """Allow removal only for devices missing from the latest inventory."""
    if entry.entry_id not in device_entry.config_entries or not hasattr(entry, "runtime_data"):
        return False

    coordinator = entry.runtime_data
    if coordinator.hub_identifier in device_entry.identifiers:
        return False

    client = coordinator.client
    return not any(
        (DOMAIN, f"{client.mac}-{device.id}") in device_entry.identifiers
        for device in client.devices
    )


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    if entry.version > 3:
        return False
    if entry.version == 1:
        mac = normalize_mac(entry.data[CONF_MAC])
        registry = er.async_get(hass)
        for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
            prefix = "klikaanklikuit-"
            if entity.unique_id.startswith(prefix):
                rest = entity.unique_id[len(prefix) :]
                if rest.split("-", 1)[0].isdigit():
                    registry.async_update_entity(
                        entity.entity_id, new_unique_id=f"{prefix}{mac}-{rest}"
                    )
        device_registry = dr.async_get(hass)
        for device in dr.async_entries_for_config_entry(device_registry, entry.entry_id):
            identifiers = {
                (domain, f"{mac}-{identifier}")
                if domain == DOMAIN and identifier.isdigit()
                else (domain, identifier)
                for domain, identifier in device.identifiers
            }
            if identifiers != device.identifiers:
                device_registry.async_update_device(device.id, new_identifiers=identifiers)
        hass.config_entries.async_update_entry(entry, unique_id=mac)
    if entry.version < 3:
        options = dict(entry.options)
        pin = options.pop(CONF_ALARM_PIN, None)
        if options.get(CONF_ENABLE_ALARM_CONTROL) and not valid_pin_verifier(
            options.get(CONF_ALARM_PIN_HASH)
        ):
            if valid_alarm_pin(pin):
                options[CONF_ALARM_PIN_HASH] = await hass.async_add_executor_job(
                    hash_alarm_pin, pin
                )
            else:
                # Preserve fail-closed behavior; the user must choose a new PIN.
                options.pop(CONF_ALARM_PIN_HASH, None)
        if not options.get(CONF_ENABLE_ALARM_CONTROL):
            options.pop(CONF_ALARM_PIN_HASH, None)
        hass.config_entries.async_update_entry(entry, version=3, options=options)
    return True
