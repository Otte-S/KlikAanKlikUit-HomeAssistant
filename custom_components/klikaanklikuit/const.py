DOMAIN = "klikaanklikuit"

CONF_TRIES = "tries"
CONF_SLEEP = "sleep"
CONF_SCAN_INTERVAL = "scan_interval"
CONF_LOCAL_IP = "local_ip"
CONF_ACTUATOR_COVERS = "actuator_covers"
CONF_INVERTED_ACTUATORS = "inverted_actuators"

DEFAULT_TRIES = 1
DEFAULT_SLEEP = 3
DEFAULT_ACTUATOR_COVERS = False


DEFAULT_SCAN_INTERVAL = 30

MANUFACTURER = "KlikAanKlikUit / Trust"
MODEL_HUB = "ICS-2000"

# Actuator (type 3) command mapping. KAKU actuator modules are one-way RF: there is no
# position feedback. Adjust these if a module turns out to use a different mapping.
ACTUATOR_FUNCTION = 0
ACTUATOR_OPEN_VALUE = 1
ACTUATOR_CLOSE_VALUE = 0
# Value that stops a moving actuator. None repeats the last direction command, which
# stops modules that treat a repeated command during movement as stop.
ACTUATOR_STOP_VALUE: int | None = None
