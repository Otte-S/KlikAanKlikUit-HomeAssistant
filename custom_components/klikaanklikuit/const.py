from typing import TypeGuard

DOMAIN = "klikaanklikuit"

CONF_TRIES = "tries"
CONF_SLEEP = "sleep"
CONF_SCAN_INTERVAL = "scan_interval"
CONF_LOCAL_IP = "local_ip"
CONF_DISCOVERED_IP = "discovered_ip"
CONF_SWAP_P1_TARIFFS = "swap_p1_tariffs"
CONF_ENABLE_ALARM_CONTROL = "enable_alarm_control"
CONF_ALARM_PIN = "alarm_control_pin"  # Legacy plaintext option and form input only.
CONF_ALARM_PIN_HASH = "alarm_control_pin_hash"

DEFAULT_TRIES = 1
DEFAULT_SLEEP = 3


DEFAULT_SCAN_INTERVAL = 30

MANUFACTURER = "KlikAanKlikUit / Trust"
MODEL_HUB = "ICS-2000"
P1_DEVICE_TYPE = 238
ALARM_DEVICE_TYPE = 240


def valid_alarm_pin(value: object) -> TypeGuard[str]:
    """Require a local PIN consisting of four to eight ASCII digits."""
    return isinstance(value, str) and 4 <= len(value) <= 8 and value.isascii() and value.isdecimal()
