from homeassistant.const import STATE_UNKNOWN
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.klikaanklikuit.api import IcsDevice
from custom_components.klikaanklikuit.const import DOMAIN

DATA = {
    "mac": "001122334455",
    "email": "private@example.com",
    "password": "secret",
    "local_ip": "10.0.0.2",
}


async def setup(hass, mock_client, options=None):
    mock_client.devices.append(IcsDevice(8, "Shutter", 3))
    mock_client.async_get_statuses.return_value[8] = [1, 65536, 0]
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=DATA["mac"], data=DATA, options=options or {}, version=2
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def call(hass, service):
    await hass.services.async_call("cover", service, {"entity_id": "cover.shutter"}, blocking=True)


async def test_actuator_stays_a_light_by_default(hass, mock_client):
    await setup(hass, mock_client)
    assert hass.states.get("light.shutter").state == "on"
    assert hass.states.get("cover.shutter") is None


async def test_actuator_becomes_a_cover_without_position(hass, mock_client):
    await setup(hass, mock_client, {"actuator_covers": True})
    assert hass.states.get("light.shutter") is None
    state = hass.states.get("cover.shutter")
    assert state.state == STATE_UNKNOWN
    assert state.attributes["assumed_state"]
    assert "current_position" not in state.attributes
    assert "device_class" not in state.attributes
    registry = er.async_get(hass)
    entity = registry.async_get("cover.shutter")
    assert entity.unique_id == "klikaanklikuit-001122334455-8-cover"


async def test_cover_commands_are_sent_once(hass, mock_client):
    await setup(hass, mock_client, {"actuator_covers": True, "tries": 3})
    await call(hass, "open_cover")
    assert mock_client.async_send.call_args.args[:4] == (8, 0, 1, 1)
    await call(hass, "close_cover")
    assert mock_client.async_send.call_args.args[:4] == (8, 0, 0, 1)
    await call(hass, "stop_cover")
    assert mock_client.async_send.call_args.args[:4] == (8, 0, 0, 1)
    assert mock_client.async_send.call_count == 3


async def test_stop_without_a_previous_command_repeats_the_cloud_state(hass, mock_client):
    await setup(hass, mock_client, {"actuator_covers": True})
    await call(hass, "stop_cover")
    assert mock_client.async_send.call_args.args[:4] == (8, 0, 1, 1)


async def test_stop_is_skipped_when_the_last_command_is_unknown(hass, mock_client):
    entry = await setup(hass, mock_client, {"actuator_covers": True})
    mock_client.async_get_statuses.return_value[8] = [None]
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    await call(hass, "stop_cover")
    mock_client.async_send.assert_not_called()


async def test_switching_the_option_removes_the_replaced_entity(hass, mock_client):
    entry = await setup(hass, mock_client)
    registry = er.async_get(hass)
    assert registry.async_get("light.shutter")
    assert registry.async_get("light.desk")

    hass.config_entries.async_update_entry(entry, options={"actuator_covers": True})
    await hass.async_block_till_done()
    assert registry.async_get("light.shutter") is None
    assert registry.async_get("cover.shutter")
    assert registry.async_get("light.desk")

    hass.config_entries.async_update_entry(entry, options={"actuator_covers": False})
    await hass.async_block_till_done()
    assert registry.async_get("cover.shutter") is None
    assert registry.async_get("light.shutter")


async def test_options_flow_defaults_to_lights_and_stores_the_choice(hass):
    entry = MockConfigEntry(domain=DOMAIN, data=DATA, version=2)
    entry.add_to_hass(hass)
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    schema = flow["data_schema"].schema
    default = next(key for key in schema if key == "actuator_covers").default()
    assert default is False
    result = await hass.config_entries.options.async_configure(
        flow["flow_id"],
        {"tries": 1, "sleep": 3, "scan_interval": 30, "local_ip": "", "actuator_covers": True},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["actuator_covers"] is True


async def test_inverted_actuator_swaps_open_and_close(hass, mock_client):
    await setup(hass, mock_client, {"actuator_covers": True, "inverted_actuators": ["8"]})
    await call(hass, "open_cover")
    assert mock_client.async_send.call_args.args[:4] == (8, 0, 0, 1)
    await call(hass, "close_cover")
    assert mock_client.async_send.call_args.args[:4] == (8, 0, 1, 1)
    await call(hass, "stop_cover")
    assert mock_client.async_send.call_args.args[:4] == (8, 0, 1, 1)


async def test_options_flow_lists_only_actuators_for_inversion(hass, mock_client):
    entry = await setup(hass, mock_client, {"actuator_covers": True})
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    field = next(key for key in flow["data_schema"].schema if key == "inverted_actuators")
    assert flow["data_schema"].schema[field].options == {"8": "Shutter"}
    assert field.default() == []
    result = await hass.config_entries.options.async_configure(
        flow["flow_id"],
        {
            "tries": 1,
            "sleep": 3,
            "scan_interval": 30,
            "local_ip": "",
            "actuator_covers": True,
            "inverted_actuators": ["8"],
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["inverted_actuators"] == ["8"]
