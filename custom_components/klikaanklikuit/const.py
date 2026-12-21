DOMAIN = "klikaanklikuit"

CONF_TRIES = "tries"
CONF_SLEEP = "sleep"
CONF_SCAN_INTERVAL = "scan_interval"
CONF_LOCAL_IP = "local_ip"
CONF_DETECTORS = "detectors"

DEFAULT_TRIES = 1
DEFAULT_SLEEP = 3
DEFAULT_DETECTORS = False


DEFAULT_SCAN_INTERVAL = 30

MANUFACTURER = "KlikAanKlikUit / Trust"
MODEL_HUB = "ICS-2000"

# Smoke (type 43) and carbon monoxide (type 47) detector status indexes.
# The battery is reported on the Zigbee scale 0-200 (200 = 100%).
DETECTOR_BATTERY_INDEX = 3
DETECTOR_BATTERY_SCALE = 2
# TODO: verify on hardware which status index changes when a detector alarms.
DETECTOR_ALARM_INDEX = 1
