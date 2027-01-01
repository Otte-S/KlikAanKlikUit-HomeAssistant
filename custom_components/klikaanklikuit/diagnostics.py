from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.redact import async_redact_data

from . import IcsConfigEntry
from .const import CONF_ALARM_PIN, CONF_ALARM_PIN_HASH, CONF_DISCOVERED_IP
from .device_classifier import classify

TO_REDACT = {
    "password",
    "email",
    "mac",
    "local_ip",
    "name",
    CONF_ALARM_PIN,
    CONF_ALARM_PIN_HASH,
    CONF_DISCOVERED_IP,
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: IcsConfigEntry
) -> dict[str, Any]:
    coordinator = entry.runtime_data
    return async_redact_data(
        {
            "entry_data": dict(entry.data),
            "entry_options": dict(entry.options),
            "local_transport_configured": bool(coordinator.client.local_ip),
            "last_command_transport": coordinator.client.last_command_transport,
            "last_update_success": coordinator.last_update_success,
            "devices": [
                {
                    "id": device.id,
                    "name": device.name,
                    "device_type": device.device_type,
                    "category": classify(device),
                    "smd_info": device.smd_info,
                    "status": (coordinator.data or {}).get(device.id),
                }
                for device in coordinator.client.devices
            ],
        },
        TO_REDACT,
    )
