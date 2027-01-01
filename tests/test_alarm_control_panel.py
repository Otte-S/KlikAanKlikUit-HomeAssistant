"""Exercise the opt-in Alarm panel using mocked hub requests."""

import asyncio
from datetime import timedelta
from unittest.mock import AsyncMock, call, patch

import pytest
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    HomeAssistantError,
    ServiceValidationError,
)
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.klikaanklikuit.api import (
    IcsAlarmRejected,
    IcsAlarmUnavailable,
    IcsAlarmUnconfirmed,
    IcsAuthError,
    IcsError,
)
from custom_components.klikaanklikuit.const import (
    CONF_ALARM_PIN,
    CONF_ALARM_PIN_HASH,
    CONF_ENABLE_ALARM_CONTROL,
    DOMAIN,
)
from custom_components.klikaanklikuit.diagnostics import async_get_config_entry_diagnostics

PLATFORM = "alarm_control_panel"
PIN = "01234"


async def setup_panel(hass, mock_client, *, enabled=True, initial_state=1):
    entry = MockConfigEntry(
        version=2,
        domain=DOMAIN,
        data={"mac": mock_client.mac, "email": "e@example.com", "password": "unused"},
        options={CONF_ENABLE_ALARM_CONTROL: True, CONF_ALARM_PIN: PIN} if enabled else {},
    )
    mock_client.async_get_statuses.return_value[9] = [initial_state]
    mock_client.async_get_alarm_status.return_value = [initial_state]
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    entity_id = er.async_get(hass).async_get_entity_id(
        PLATFORM, DOMAIN, f"klikaanklikuit-{mock_client.mac}-9-alarm-control"
    )
    return entry, entity_id


async def command(hass, entity_id, service, code=PIN):
    data = {"entity_id": entity_id}
    if code is not None:
        data["code"] = code
    await hass.services.async_call(PLATFORM, service, data, blocking=True)


async def test_alarm_panel_is_not_exposed_by_default(hass, mock_client):
    entry, panel = await setup_panel(hass, mock_client, enabled=False)
    assert panel is None
    assert any(
        entity.unique_id.endswith("-alarm-state")
        for entity in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    )
    mock_client.async_send_alarm.assert_not_called()


@pytest.mark.parametrize("service", ["alarm_arm_away", "alarm_disarm"])
@pytest.mark.parametrize("pin", [None, "9999"])
async def test_alarm_panel_checks_pin_for_both_actions(hass, mock_client, service, pin):
    _, panel = await setup_panel(hass, mock_client)
    with pytest.raises(ServiceValidationError):
        await command(hass, panel, service, pin)
    mock_client.async_send_alarm.assert_not_called()


async def test_disabling_controls_during_pin_verification_blocks_command(hass, mock_client):
    entry, panel = await setup_panel(hass, mock_client)
    started = asyncio.Event()
    finish = asyncio.Event()

    async def verify_later(*args):
        started.set()
        await finish.wait()
        return True

    with (
        patch.object(hass, "async_add_executor_job", side_effect=verify_later),
        patch.object(hass.config_entries, "async_reload", AsyncMock()),
    ):
        task = hass.async_create_task(command(hass, panel, "alarm_disarm"))
        await started.wait()
        hass.config_entries.async_update_entry(entry, options={CONF_ENABLE_ALARM_CONTROL: False})
        finish.set()
        with pytest.raises(ServiceValidationError):
            await task
        await hass.async_block_till_done()
    mock_client.async_send_alarm.assert_not_called()


async def test_arming_requires_fresh_disarmed_status(hass, mock_client):
    _, panel = await setup_panel(hass, mock_client)
    assert hass.states.get(panel).state == "disarmed"
    mock_client.async_get_alarm_status.return_value = [3]
    with pytest.raises(ServiceValidationError) as caught:
        await command(hass, panel, "alarm_arm_away")
    assert caught.value.translation_key == "alarm_not_disarmed"
    mock_client.async_send_alarm.assert_not_called()


async def test_alarm_control_tracks_walkout_and_cancel_without_optimistic_state(hass, mock_client):
    entry, panel = await setup_panel(hass, mock_client)
    coordinator = entry.runtime_data
    with patch.object(coordinator, "async_request_refresh", AsyncMock()):
        await command(hass, panel, "alarm_arm_away")
        mock_client.async_send_alarm.assert_awaited_once_with(9, arm=True)
        assert hass.states.get(panel).state == "disarmed"
        assert coordinator.update_interval == timedelta(seconds=3)

        for status in (2, 3):
            mock_client.async_get_alarm_status.return_value = [status]
            await coordinator.async_refresh()
            assert hass.states.get(panel).state == "arming"

        await command(hass, panel, "alarm_disarm")
        mock_client.async_send_alarm.assert_awaited_with(9, arm=False)
        assert mock_client.async_send_alarm.await_count == 2
        assert hass.states.get(panel).state == "arming"
        mock_client.async_get_alarm_status.return_value = [1]
        await coordinator.async_refresh()
        assert hass.states.get(panel).state == "disarmed"
        assert coordinator.update_interval == timedelta(seconds=30)

    mock_client.async_get_statuses.assert_awaited_once()
    mock_client.async_send.assert_not_called()


async def test_slow_post_arm_refresh_does_not_block_disarm(hass, mock_client):
    entry, panel = await setup_panel(hass, mock_client)
    refreshing = asyncio.Event()
    finish_refresh = asyncio.Event()

    async def refresh():
        if not refreshing.is_set():
            refreshing.set()
            await finish_refresh.wait()

    with patch.object(entry.runtime_data, "async_request_refresh", side_effect=refresh):
        arm_task = hass.async_create_task(command(hass, panel, "alarm_arm_away"))
        try:
            async with asyncio.timeout(2):
                await refreshing.wait()
                await command(hass, panel, "alarm_disarm")
        finally:
            finish_refresh.set()
            await arm_task

    assert mock_client.async_send_alarm.await_args_list == [call(9, arm=True), call(9, arm=False)]


@pytest.mark.parametrize(
    ("code", "state"), [(4, "armed_away"), (5, STATE_UNKNOWN), (6, "triggered")]
)
async def test_alarm_panel_reports_only_observed_states(hass, mock_client, code, state):
    _, panel = await setup_panel(hass, mock_client, initial_state=code)
    assert hass.states.get(panel).state == state


async def test_arming_error_is_reported_without_claiming_armed_or_disarmed(hass, mock_client):
    entry, panel = await setup_panel(hass, mock_client)
    coordinator = entry.runtime_data
    with (
        patch.object(coordinator, "async_request_refresh", AsyncMock()),
        patch(
            "custom_components.klikaanklikuit.alarm_control_panel.persistent_notification.async_create"
        ) as notify,
    ):
        await command(hass, panel, "alarm_arm_away")
        mock_client.async_get_alarm_status.return_value = [2]
        await coordinator.async_refresh()
        assert hass.states.get(panel).state == "arming"
        notify.assert_not_called()

        mock_client.async_get_alarm_status.return_value = [5]
        await coordinator.async_refresh()
        panel_state = hass.states.get(panel)
        assert panel_state.state == STATE_UNKNOWN
        assert panel_state.attributes["state_code"] == 5
        assert panel_state.attributes["arming_error"] is True
        assert coordinator.update_interval == timedelta(seconds=30)
        assert any(state.state == "arm_error" for state in hass.states.async_all("sensor"))

        mock_client.async_get_statuses.return_value[9] = [5]
        await coordinator.async_refresh()
        notify.assert_called_once()
        assert notify.call_args.kwargs["notification_id"] == f"{panel}_arming_error"

    mock_client.async_send_alarm.assert_awaited_once_with(9, arm=True)


async def test_alarm_timeout_reports_unknown_outcome_and_keeps_polling(hass, mock_client):
    entry, panel = await setup_panel(hass, mock_client, initial_state=3)
    coordinator = entry.runtime_data
    mock_client.async_send_alarm.side_effect = IcsAlarmUnconfirmed("outcome is unknown")
    with patch.object(coordinator, "async_request_refresh", AsyncMock()):
        with pytest.raises(HomeAssistantError) as caught:
            await command(hass, panel, "alarm_disarm")
        assert caught.value.translation_key == "alarm_command_unconfirmed"
        assert coordinator.update_interval == timedelta(seconds=3)
        assert hass.states.get(panel).state == "arming"
        mock_client.async_get_alarm_status.side_effect = IcsError("read failed")
        await coordinator.async_refresh()
        assert hass.states.get(panel).state == STATE_UNAVAILABLE
        assert hass.states.get("light.desk").state == "on"
        mock_client.async_get_alarm_status.side_effect = None
        mock_client.async_get_alarm_status.return_value = [1]
        await coordinator.async_refresh()
        assert hass.states.get(panel).state == "disarmed"
    mock_client.async_send_alarm.assert_awaited_once_with(9, arm=False)
    mock_client.async_send.assert_not_called()


@pytest.mark.parametrize(
    ("error", "translation_key"),
    [(IcsAlarmUnavailable(), "alarm_lan_required"), (IcsAlarmRejected(), "alarm_command_rejected")],
)
async def test_alarm_control_surfaces_failure_without_retry(
    hass, mock_client, error, translation_key
):
    _, panel = await setup_panel(hass, mock_client)
    mock_client.async_send_alarm.side_effect = error
    with pytest.raises(HomeAssistantError) as caught:
        await command(hass, panel, "alarm_disarm")
    assert caught.value.translation_key == translation_key
    mock_client.async_send_alarm.assert_awaited_once_with(9, arm=False)


async def test_alarm_arm_is_blocked_while_previous_arm_is_pending(hass, mock_client):
    entry, panel = await setup_panel(hass, mock_client)
    with patch.object(entry.runtime_data, "async_request_refresh", AsyncMock()):
        await command(hass, panel, "alarm_arm_away")
        with pytest.raises(ServiceValidationError) as caught:
            await command(hass, panel, "alarm_arm_away")
    assert caught.value.translation_key == "alarm_command_busy"
    mock_client.async_send_alarm.assert_awaited_once_with(9, arm=True)


async def test_arming_read_failure_fails_closed(hass, mock_client):
    _, panel = await setup_panel(hass, mock_client)
    mock_client.async_get_alarm_status.side_effect = IcsError("read failed")
    with pytest.raises(ServiceValidationError) as caught:
        await command(hass, panel, "alarm_arm_away")
    assert caught.value.translation_key == "alarm_not_disarmed"
    mock_client.async_send_alarm.assert_not_called()


async def test_alarm_authentication_failure_is_not_retried(hass, mock_client):
    entry, _ = await setup_panel(hass, mock_client)
    device = next(device for device in mock_client.devices if device.id == 9)
    mock_client.async_send_alarm.side_effect = IcsAuthError()
    with pytest.raises(ConfigEntryAuthFailed):
        await entry.runtime_data.async_alarm_command(device, arm=False)
    mock_client.async_send_alarm.assert_awaited_once_with(9, arm=False)


async def test_alarm_controls_refuse_commands_when_disabled(hass, mock_client):
    entry, _ = await setup_panel(hass, mock_client, enabled=False)
    device = next(device for device in mock_client.devices if device.id == 9)
    with pytest.raises(ServiceValidationError) as caught:
        await entry.runtime_data.async_alarm_command(device, arm=False)
    assert caught.value.translation_key == "alarm_control_disabled"
    mock_client.async_send_alarm.assert_not_called()


async def test_expired_alarm_watch_restores_normal_polling(hass, mock_client):
    entry, panel = await setup_panel(hass, mock_client)
    coordinator = entry.runtime_data
    with patch.object(coordinator, "async_request_refresh", AsyncMock()):
        await command(hass, panel, "alarm_arm_away")
    assert coordinator.update_interval == timedelta(seconds=3)
    coordinator._alarm_watch.until = 0
    assert coordinator._active_alarm_watch() is None
    assert coordinator.update_interval == timedelta(seconds=30)


async def test_alarm_pin_is_redacted_from_diagnostics(hass, mock_client):
    entry, _ = await setup_panel(hass, mock_client)
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert CONF_ALARM_PIN not in diagnostics["entry_options"]
    assert diagnostics["entry_options"][CONF_ALARM_PIN_HASH] == "**REDACTED**"
