import time
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.template import Template
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.klikaanklikuit import (
    async_migrate_entry,
    async_remove_config_entry_device,
)
from custom_components.klikaanklikuit.api import IcsAuthError, IcsDevice, IcsError
from custom_components.klikaanklikuit.const import CONF_SWAP_P1_TARIFFS, DOMAIN
from custom_components.klikaanklikuit.coordinator import DEVICE_REFRESH_INTERVAL
from custom_components.klikaanklikuit.device_classifier import classify
from custom_components.klikaanklikuit.diagnostics import async_get_config_entry_diagnostics

DATA = {
    "mac": "001122334455",
    "email": "private@example.com",
    "password": "secret",
    "local_ip": "10.0.0.2",
}


async def setup(hass):
    entry = MockConfigEntry(domain=DOMAIN, unique_id=DATA["mac"], data=DATA, version=2)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


@pytest.mark.parametrize("device_type", [3, 12])
async def test_actuator_and_remote_are_not_exposed_as_controllable_lights(
    hass, mock_client, device_type
):
    mock_client.devices.append(IcsDevice(50, "Not a light", device_type))
    entry = await setup(hass)
    assert classify(IcsDevice(50, "Not a light", device_type)) is None
    assert not any(
        entity.unique_id == f"klikaanklikuit-{mock_client.mac}-50"
        for entity in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    )
    mock_client.async_send.assert_not_called()


async def test_platforms_types_and_experimental_input_defaults(hass, mock_client):
    entry = await setup(hass)
    registry = er.async_get(hass)
    entities = er.async_entries_for_config_entry(registry, entry.entry_id)
    assert len(entities) == 31
    assert hass.states.get("sensor.climate_temperature").state == "21.5"
    assert hass.states.get("sensor.climate_humidity").state == "45.0"
    assert hass.states.get("light.dimmer").attributes["brightness"] == 128
    assert hass.states.get("binary_sensor.contact").state == "on"
    alarm_state = next(entity for entity in entities if "-alarm-state" in entity.unique_id)
    expected_p1_values = {
        "energy_consumed_high_tariff": "1837.881",
        "energy_consumed_low_tariff": "1139.225",
        "energy_produced_high_tariff": "644.397",
        "energy_produced_low_tariff": "1640.166",
        "power_consumption": "698.0",
        "power_production": "0.0",
    }
    for key, expected in expected_p1_values.items():
        entity = next(entity for entity in entities if f"-p1-{key}" in entity.unique_id)
        assert hass.states.get(entity.entity_id).state == expected
    assert hass.states.get(alarm_state.entity_id).state == "walkout_time"
    assert hass.states.get(alarm_state.entity_id).attributes["inferred_mapping"] is False
    doorbell = next(e for e in entities if e.entity_id == "binary_sensor.doorbell")
    assert doorbell.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    assert not any(e.entity_id.endswith("unknown") for e in entities)
    route = next(entity for entity in entities if "-command-route" in entity.unique_id)
    route_state = hass.states.get(route.entity_id)
    assert route_state.state == "local_udp_preferred"
    assert route_state.attributes["last_command_transport"] == "not_used"


async def test_swapping_p1_tariffs_preserves_entity_ids_and_live_power(hass, mock_client):
    entry = await setup(hass)
    registry = er.async_get(hass)
    entity_ids = {
        entity.unique_id.split("-p1-", 1)[1]: entity.entity_id
        for entity in er.async_entries_for_config_entry(registry, entry.entry_id)
        if "-p1-" in entity.unique_id
    }

    flow = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        flow["flow_id"], {CONF_SWAP_P1_TARIFFS: True}
    )
    await hass.async_block_till_done(wait_background_tasks=True)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_SWAP_P1_TARIFFS] is True
    expected = {
        "energy_consumed_high_tariff": ("1139.225", 0),
        "energy_consumed_low_tariff": ("1837.881", 1),
        "energy_produced_high_tariff": ("1640.166", 2),
        "energy_produced_low_tariff": ("644.397", 3),
        "power_consumption": ("698.0", 4),
        "power_production": ("0.0", 5),
    }
    for key, (value, index) in expected.items():
        state = hass.states.get(entity_ids[key])
        assert state.state == value
        assert state.attributes["function_index"] == index


async def test_alarm_accessories_are_registered_under_alarm_module(hass, mock_client):
    entry = await setup(hass)
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    alarm = next(device for device in devices if device.name == "Alarm Module")
    expected_names = {
        "Remote control",
        "Contact sensor (garage)",
        "Motion sensor hallway",
        "Siren",
    }
    accessories = [device for device in devices if device.name in expected_names]

    assert {device.name for device in accessories} == expected_names
    assert all(device.via_device_id == alarm.id for device in accessories)
    expected_fields = {
        "Remote control": {"armed", "battery_low"},
        "Contact sensor (garage)": {"armed", "contact_open", "battery_low", "connected"},
        "Motion sensor hallway": {"armed", "motion", "tamper", "battery_low", "connected"},
        "Siren": {"armed", "tamper", "battery_low", "connected"},
    }
    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    for device in accessories:
        fields = {
            entity.unique_id.split("-alarm-accessory-")[1]
            for entity in entities
            if entity.device_id == device.id and "-alarm-accessory-" in entity.unique_id
        }
        assert fields == expected_fields[device.name]
    mock_client.async_send.assert_not_called()


@pytest.mark.parametrize(
    ("device_id", "status", "expected"),
    [
        (10, [39, 0], {"armed": "off", "battery_low": "on"}),
        (10, [0, 1], {"armed": STATE_UNKNOWN}),
        (
            11,
            [38, 22, 1, 1],
            {"armed": "on", "contact_open": "on", "battery_low": "off", "connected": "on"},
        ),
        (11, [39, 23, 0, 1], {"contact_open": "off", "battery_low": "on", "connected": "on"}),
        (11, [39, 0, 1, 1], {"contact_open": STATE_UNKNOWN}),
        (12, [39, 22, 25, 1, 1], {"motion": "on", "tamper": "on", "connected": "on"}),
        (12, [39, 0, 0, 1, 1], {"motion": "off", "tamper": "off", "battery_low": "off"}),
        (
            12,
            [38, 22, 25, 0, 0],
            {
                "armed": STATE_UNKNOWN,
                "motion": STATE_UNKNOWN,
                "tamper": STATE_UNKNOWN,
                "battery_low": STATE_UNKNOWN,
                "connected": "off",
            },
        ),
        (12, [39, 22, 25, 0], {"motion": STATE_UNKNOWN, "connected": STATE_UNKNOWN}),
        (12, [], {"motion": STATE_UNAVAILABLE, "connected": STATE_UNAVAILABLE}),
        (13, [39, 0, 0, 0, 25, 0, 1], {"tamper": "on", "battery_low": "on", "connected": "on"}),
    ],
)
async def test_alarm_accessory_flags(hass, mock_client, device_id, status, expected):
    entry = await setup(hass)
    mock_client.async_get_statuses.return_value = {
        **mock_client.async_get_statuses.return_value,
        device_id: status,
    }
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    registry = er.async_get(hass)
    for kind, expected_state in expected.items():
        unique_id = f"klikaanklikuit-{mock_client.mac}-{device_id}-alarm-accessory-{kind}"
        entity_id = registry.async_get_entity_id("binary_sensor", DOMAIN, unique_id)
        assert hass.states.get(entity_id).state == expected_state
    mock_client.async_send.assert_not_called()


async def test_alarm_accessory_summary_counts_only_reported_states(hass, mock_client):
    mock_client.async_get_statuses.return_value.update(
        {
            10: [39, 0],  # Remote: low battery, no connection flag.
            11: [39, 23, 0, 0],  # Offline: the battery flag is not counted.
            12: [39, 0, 0, 0],  # Missing connection flag for a motion sensor.
            13: [39, 0, 0, 0, 0, 1, 1],  # Online, battery OK.
        }
    )
    entry = await setup(hass)
    registry = er.async_get(hass)
    summary_id = registry.async_get_entity_id(
        "sensor", DOMAIN, "klikaanklikuit-001122334455-9-alarm-accessory-summary"
    )
    summary = registry.async_get(summary_id)
    alarm_id = registry.async_get_entity_id(
        "sensor", DOMAIN, "klikaanklikuit-001122334455-9-alarm-state"
    )
    assert summary.device_id == registry.async_get(alarm_id).device_id
    assert summary.disabled_by is None
    state = hass.states.get(summary_id)
    assert (
        state.state == "1 online · 1 offline · 1 reported low battery · 2 without connection status"
    )
    assert {
        key: state.attributes[key]
        for key in (
            "accessories",
            "connection_unknown",
            "connection_not_reported",
            "battery_unknown",
        )
    } == {
        "accessories": 4,
        "connection_unknown": 1,
        "connection_not_reported": 1,
        "battery_unknown": 2,
    }

    mock_client.async_get_statuses.return_value[11] = [39, 23, 0, 1]
    await entry.runtime_data.async_refresh()
    assert hass.states.get(summary_id).attributes["low_battery"] == 2
    assert hass.states.get(summary_id).attributes["online"] == 2

    mock_client.async_get_devices.return_value = [
        device for device in mock_client.devices if device.device_type not in (16, 17, 18, 20)
    ]
    entry.runtime_data._last_device_refresh = time.monotonic() - DEVICE_REFRESH_INTERVAL - 1
    await entry.runtime_data.async_refresh()
    assert hass.states.get(summary_id).state == "No accessories"
    assert hass.states.get(summary_id).attributes["accessories"] == 0

    mock_client.async_get_statuses.side_effect = IcsError("cloud unavailable")
    await entry.runtime_data.async_refresh()
    assert hass.states.get(summary_id).state == STATE_UNAVAILABLE


@pytest.fixture
def alarm_card_content():
    card = Path(__file__).resolve().parents[1] / "examples" / "alarm-accessories-card.yaml"
    return yaml.safe_load(card.read_text(encoding="utf-8"))["content"]


async def test_alarm_accessories_markdown_card_renders_current_devices(
    hass, mock_client, alarm_card_content
):
    mock_client.async_get_statuses.return_value.update(
        {
            10: [39, 0],
            11: [38, 22, 1, 1],
            12: [38, 22, 25, 0, 0],
            13: [],
        }
    )
    await setup(hass)
    table = Template(alarm_card_content, hass).async_render()

    assert "| Contact sensor (garage) | ✅ Armed | OK | Online | Open |" in table
    assert "| Motion sensor hallway | — | — | Offline | — |" in table
    assert "| Remote control | ❌ Disarmed | 🔴 Low | — | — |" in table
    assert "| Siren | — | — | — | — |" in table
    assert "| Desk |" not in table


async def test_command_route_shows_cloud_only_without_local_ip(hass, mock_client):
    mock_client.local_ip = ""
    entry = await setup(hass)
    route = next(
        entity
        for entity in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        if "-command-route" in entity.unique_id
    )
    assert hass.states.get(route.entity_id).state == "cloud_only"


@pytest.mark.parametrize(
    ("domain", "service", "entity_id"),
    [("light", "turn_on", "light.desk"), ("button", "press", "button.gong")],
)
async def test_platform_command_failures_are_reported(
    hass, mock_client, domain, service, entity_id
):
    await setup(hass)
    mock_client.async_send.side_effect = IcsError("connection failed")
    with pytest.raises(HomeAssistantError) as caught:
        await hass.services.async_call(domain, service, {"entity_id": entity_id}, blocking=True)
    assert caught.value.translation_key == "command_failed"
    mock_client.async_send.assert_awaited_once()


async def test_command_route_records_last_transport(hass, mock_client):
    entry = await setup(hass)

    async def send_locally(*args, **kwargs):
        mock_client.last_command_transport = "local_udp"

    mock_client.async_send.side_effect = send_locally
    await hass.services.async_call("light", "turn_on", {"entity_id": "light.desk"}, blocking=True)
    await hass.async_block_till_done()

    route = next(
        entity
        for entity in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        if "-command-route" in entity.unique_id
    )
    assert hass.states.get(route.entity_id).attributes["last_command_transport"] == "local_udp"


async def test_new_devices_are_added_without_reloading_integration(hass, mock_client):
    entry = await setup(hass)
    new_devices = [
        IcsDevice(20, "New lamp", 1),
        IcsDevice(21, "New P1", 238),
        IcsDevice(22, "New motion sensor", 18),
    ]
    mock_client.async_get_devices.return_value = [*mock_client.devices, *new_devices]
    entry.runtime_data._last_device_refresh = time.monotonic() - DEVICE_REFRESH_INTERVAL - 1

    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)

    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    assert any(entity.unique_id == "klikaanklikuit-001122334455-20" for entity in entities)
    assert any(
        entity.unique_id == "klikaanklikuit-001122334455-21-p1-power_consumption"
        for entity in entities
    )
    motion = next(
        entity
        for entity in entities
        if entity.unique_id == "klikaanklikuit-001122334455-22-alarm-accessory-motion"
    )
    registry = dr.async_get(hass)
    alarm = next(
        device
        for device in dr.async_entries_for_config_entry(registry, entry.entry_id)
        if (DOMAIN, "001122334455-9") in device.identifiers
    )
    assert registry.async_get(motion.device_id).via_device_id == alarm.id


@pytest.mark.parametrize("device_id", [1, 12])
async def test_only_stale_child_devices_can_be_removed(hass, mock_client, device_id):
    entry = await setup(hass)
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    hub = next(device for device in devices if (DOMAIN, entry.entry_id) in device.identifiers)
    identifier = (DOMAIN, f"{mock_client.mac}-{device_id}")
    child = next(device for device in devices if identifier in device.identifiers)

    assert not await async_remove_config_entry_device(hass, entry, hub)
    assert not await async_remove_config_entry_device(hass, entry, child)

    mock_client.async_get_devices.return_value = [
        device for device in mock_client.devices if device.id != device_id
    ]
    entry.runtime_data._last_device_refresh = time.monotonic() - DEVICE_REFRESH_INTERVAL - 1
    await entry.runtime_data.async_refresh()

    assert await async_remove_config_entry_device(hass, entry, child)


@pytest.mark.parametrize(
    ("code", "expected_state", "observed_live"),
    [
        (0, "unknown", False),
        (1, "disarmed", True),
        (2, "arming_sensor_check", True),
        (3, "walkout_time", True),
        (4, "armed", True),
        (5, "arm_error", False),
        (6, "alarm_triggered", False),
    ],
)
async def test_alarm_state_mapping(hass, mock_client, code, expected_state, observed_live):
    entry = await setup(hass)
    mock_client.async_get_statuses.return_value = {
        **mock_client.async_get_statuses.return_value,
        9: [code] + [0] * 16,
    }
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    registry = er.async_get(hass)
    alarm = next(
        entity
        for entity in er.async_entries_for_config_entry(registry, entry.entry_id)
        if "-alarm-state" in entity.unique_id
    )
    state = hass.states.get(alarm.entity_id)
    assert state.state == expected_state
    assert state.attributes["state_code"] == code
    assert state.attributes["inferred_mapping"] is False
    assert state.attributes["observed_live"] is observed_live
    assert state.attributes["raw_function_values"] == [code] + [0] * 16


async def test_zigbee_dimming_uses_zigbee_functions_and_power_on(hass, mock_client):
    await setup(hass)
    await hass.services.async_call(
        "light", "turn_on", {"entity_id": "light.dimmer", "brightness": 128}, blocking=True
    )
    assert mock_client.async_send.call_args_list[0].args[:3] == (2, 4, 127)
    assert mock_client.async_send.call_args_list[1].args[:3] == (2, 3, 1)
    assert hass.states.get("light.dimmer").state == "on"


async def test_zero_brightness_turns_off(hass, mock_client):
    await setup(hass)
    await hass.services.async_call(
        "light", "turn_on", {"entity_id": "light.dimmer", "brightness": 0}, blocking=True
    )
    assert mock_client.async_send.call_args.args[:3] == (2, 3, 0)


async def test_cloud_failure_marks_sensors_unavailable_but_keeps_local_commands(hass, mock_client):
    entry = await setup(hass)
    mock_client.async_get_statuses.side_effect = IcsError("Cloud unavailable")
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert not entry.runtime_data.last_update_success
    assert hass.states.get("sensor.climate_temperature").state == STATE_UNAVAILABLE
    assert hass.states.get("light.desk").state != STATE_UNAVAILABLE
    assert hass.states.get("light.desk").attributes["assumed_state"]


async def test_auth_failure_requests_reauthentication(hass, mock_client):
    entry = await setup(hass)
    mock_client.async_get_statuses.side_effect = IcsAuthError()
    with pytest.raises(ConfigEntryAuthFailed):
        await entry.runtime_data._async_update_data()


async def test_optimistic_brightness_not_dropped_when_only_power_matches(hass, mock_client):
    entry = await setup(hass)
    mock_client.async_get_statuses.return_value[2] = [0, 0, 0, 1, 20]
    await hass.services.async_call(
        "light", "turn_on", {"entity_id": "light.dimmer", "brightness": 200}, blocking=True
    )
    assert hass.states.get("light.dimmer").attributes["brightness"] == 200
    mock_client.async_get_statuses.return_value[2] = [0, 0, 0, 1, 199]
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get("light.dimmer").attributes["brightness"] == 200


async def test_diagnostics_redact_account_and_addresses(hass, mock_client):
    entry = await setup(hass)
    text = str(await async_get_config_entry_diagnostics(hass, entry))
    for private in (DATA["email"], DATA["password"], DATA["mac"], DATA["local_ip"], "Climate"):
        assert private not in text


async def test_migration_preserves_entity_ids_and_scopes_devices_to_hub(hass):
    entry = MockConfigEntry(domain=DOMAIN, data=DATA, unique_id=DATA["mac"], version=1)
    entry.add_to_hass(hass)
    devices = dr.async_get(hass)
    device = devices.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, "42")}, name="My lamp"
    )
    registry = er.async_get(hass)
    entity = registry.async_get_or_create(
        "light",
        DOMAIN,
        "klikaanklikuit-42",
        config_entry=entry,
        device_id=device.id,
        suggested_object_id="custom_lamp",
    )
    assert await async_migrate_entry(hass, entry)
    migrated = registry.async_get(entity.entity_id)
    assert migrated.entity_id == "light.custom_lamp"
    assert migrated.unique_id == "klikaanklikuit-001122334455-42"
    assert devices.async_get(device.id).identifiers == {(DOMAIN, "001122334455-42")}
    assert entry.version == 3


async def test_setup_connection_error_retries(hass, mock_client):
    mock_client.async_login.side_effect = IcsError("Offline")
    entry = MockConfigEntry(domain=DOMAIN, data=DATA, version=2)
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state.value == "setup_retry"


async def test_cleared_local_ip_overrides_old_entry_data(hass, mock_client):
    entry = MockConfigEntry(domain=DOMAIN, data=DATA, options={"local_ip": ""}, version=2)
    entry.add_to_hass(hass)
    with patch("custom_components.klikaanklikuit.IcsClient", return_value=mock_client) as factory:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert factory.call_args.args[-1] == ""


async def test_classic_dimmer_uses_fifteen_steps(hass, mock_client):
    from custom_components.klikaanklikuit.api import IcsDevice

    mock_client.devices[1] = IcsDevice(2, "Dimmer", 2)
    mock_client.async_get_statuses.return_value[2] = [1, 15]
    await setup(hass)
    await hass.services.async_call(
        "light", "turn_on", {"entity_id": "light.dimmer", "brightness": 128}, blocking=True
    )
    assert mock_client.async_send.call_args_list[0].args[:3] == (2, 1, 8)
    assert mock_client.async_send.call_args_list[1].args[:3] == (2, 0, 1)


async def test_missing_status_only_disables_affected_sensors(hass, mock_client):
    entry = await setup(hass)
    mock_client.async_get_statuses.return_value = {1: [1], 2: [0, 0, 0, 1, 127], 3: []}
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get("sensor.climate_temperature").state == STATE_UNAVAILABLE
    assert hass.states.get("light.desk").state == "on"


def test_two_hubs_get_distinct_device_and_entity_ids(hass, mock_client):
    from custom_components.klikaanklikuit.api import IcsDevice
    from custom_components.klikaanklikuit.coordinator import Ics2000Coordinator
    from custom_components.klikaanklikuit.light import Ics2000Light

    entry = MockConfigEntry(domain=DOMAIN, data=DATA, version=2)
    coordinator = Ics2000Coordinator(hass, entry, mock_client)
    first = Ics2000Light(coordinator, IcsDevice(1, "Desk", 1))
    mock_client.mac = "aabbccddeeff"
    second = Ics2000Light(coordinator, IcsDevice(1, "Desk", 1))
    assert first.unique_id != second.unique_id
    assert first.device_info["identifiers"] != second.device_info["identifiers"]
