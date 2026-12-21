from homeassistant.const import STATE_UNAVAILABLE, EntityCategory
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.klikaanklikuit.api import IcsDevice
from custom_components.klikaanklikuit.const import DETECTOR_ALARM_INDEX, DOMAIN

DATA = {
    "mac": "001122334455",
    "email": "private@example.com",
    "password": "secret",
    "local_ip": "10.0.0.2",
}
NORMAL = [1, 0, 0, 200, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]


async def setup(hass, mock_client, options=None):
    mock_client.devices.extend([IcsDevice(9, "Hallway", 43), IcsDevice(10, "Boiler room", 47)])
    mock_client.async_get_statuses.return_value[9] = list(NORMAL)
    mock_client.async_get_statuses.return_value[10] = list(NORMAL)
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=DATA["mac"], data=DATA, options=options or {}, version=2
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def refresh(hass, entry):
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()


async def test_detectors_are_not_exposed_by_default(hass, mock_client, caplog):
    entry = await setup(hass, mock_client)
    registry = er.async_get(hass)
    entities = er.async_entries_for_config_entry(registry, entry.entry_id)
    assert len(entities) == 7
    assert "Unsupported ICS-2000 device type 43" in caplog.text
    assert "Unsupported ICS-2000 device type 47" in caplog.text


async def test_detectors_get_an_alarm_and_a_battery_sensor(hass, mock_client, caplog):
    await setup(hass, mock_client, {"detectors": True})
    smoke = hass.states.get("binary_sensor.hallway")
    co = hass.states.get("binary_sensor.boiler_room")
    assert smoke.state == "off"
    assert smoke.attributes["device_class"] == "smoke"
    assert co.state == "off"
    assert co.attributes["device_class"] == "carbon_monoxide"
    battery = hass.states.get("sensor.hallway_battery")
    assert battery.state == "100"
    assert battery.attributes["unit_of_measurement"] == "%"
    registry = er.async_get(hass)
    assert registry.async_get("sensor.hallway_battery").entity_category is EntityCategory.DIAGNOSTIC
    assert registry.async_get("binary_sensor.hallway").unique_id == (
        "klikaanklikuit-001122334455-9-alarm"
    )
    assert registry.async_get("sensor.hallway_battery").unique_id == (
        "klikaanklikuit-001122334455-9-battery"
    )
    assert "Unsupported ICS-2000 device type 43" not in caplog.text


async def test_alarm_follows_the_alarm_index(hass, mock_client):
    entry = await setup(hass, mock_client, {"detectors": True})
    mock_client.async_get_statuses.return_value[9][DETECTOR_ALARM_INDEX] = 1
    await refresh(hass, entry)
    assert hass.states.get("binary_sensor.hallway").state == "on"
    assert hass.states.get("binary_sensor.boiler_room").state == "off"


async def test_battery_uses_the_zigbee_scale_and_rejects_invalid_values(hass, mock_client):
    entry = await setup(hass, mock_client, {"detectors": True})
    mock_client.async_get_statuses.return_value[9][3] = 151
    await refresh(hass, entry)
    assert hass.states.get("sensor.hallway_battery").state == "76"
    mock_client.async_get_statuses.return_value[9][3] = 255
    await refresh(hass, entry)
    assert hass.states.get("sensor.hallway_battery").state == STATE_UNAVAILABLE


async def test_missing_status_makes_detector_entities_unavailable(hass, mock_client):
    entry = await setup(hass, mock_client, {"detectors": True})
    del mock_client.async_get_statuses.return_value[9]
    await refresh(hass, entry)
    assert hass.states.get("binary_sensor.hallway").state == STATE_UNAVAILABLE
    assert hass.states.get("sensor.hallway_battery").state == STATE_UNAVAILABLE
    assert hass.states.get("binary_sensor.boiler_room").state == "off"


async def test_options_flow_defaults_to_off_and_stores_the_choice(hass):
    entry = MockConfigEntry(domain=DOMAIN, data=DATA, version=2)
    entry.add_to_hass(hass)
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    default = next(key for key in flow["data_schema"].schema if key == "detectors").default()
    assert default is False
    result = await hass.config_entries.options.async_configure(
        flow["flow_id"],
        {"tries": 1, "sleep": 3, "scan_interval": 30, "local_ip": "", "detectors": True},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["detectors"] is True
