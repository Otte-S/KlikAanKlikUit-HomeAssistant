"""Exercise the alarm notification blueprint with mock services, never real devices."""

from pathlib import Path
from unittest.mock import Mock

from homeassistant.exceptions import HomeAssistantError
from homeassistant.setup import async_setup_component

BLUEPRINT = (
    Path(__file__).parents[1] / "blueprints/automation/klikaanklikuit/alarm_notifications.yaml"
)


def install_blueprint(destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(BLUEPRINT.read_text(encoding="utf-8"), encoding="utf-8")


async def test_alarm_notification_blueprint_routes_state_transitions(hass):
    destination = Path(
        hass.config.path("blueprints/automation/klikaanklikuit/alarm_notifications.yaml")
    )
    await hass.async_add_executor_job(install_blueprint, destination)
    push = Mock()
    second_push = Mock()
    sms = Mock()
    hass.services.async_register("test_notifications", "push", push)
    hass.services.async_register("test_notifications", "push_two", second_push)
    hass.services.async_register("test_notifications", "sms", sms)
    hass.states.async_set("sensor.test_alarm", "disarmed")
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": [
                {
                    "alias": "Test alarm notification blueprint",
                    "use_blueprint": {
                        "path": "klikaanklikuit/alarm_notifications.yaml",
                        "input": {
                            "alarm_state": "sensor.test_alarm",
                            "push_actions": [
                                {
                                    "parallel": [
                                        {
                                            "sequence": [
                                                {
                                                    "action": "test_notifications.push",
                                                    "data": {"message": "{{ alarm_message }}"},
                                                }
                                            ]
                                        },
                                        {
                                            "sequence": [
                                                {
                                                    "action": "test_notifications.push_two",
                                                    "data": {"message": "{{ alarm_message }}"},
                                                }
                                            ]
                                        },
                                    ]
                                }
                            ],
                            "sms_actions": [
                                {
                                    "action": "test_notifications.sms",
                                    "data": {"message": "{{ alarm_message }}"},
                                }
                            ],
                        },
                    },
                }
            ]
        },
    )
    await hass.async_block_till_done()

    hass.states.async_set("sensor.test_alarm", "arm_error")
    await hass.async_block_till_done()
    assert push.call_count == 1
    assert "arming failed" in push.call_args.args[0].data["message"]
    assert second_push.call_count == 1
    assert second_push.call_args.args[0].data["message"] == push.call_args.args[0].data["message"]
    sms.assert_not_called()

    # Attribute-only updates in the same state must not send another alert.
    hass.states.async_set("sensor.test_alarm", "arm_error", {"detail": "unchanged"})
    await hass.async_block_till_done()
    assert push.call_count == 1
    sms.assert_not_called()

    hass.states.async_set("sensor.test_alarm", "alarm_triggered")
    await hass.async_block_till_done()
    assert push.call_count == 2
    assert sms.call_count == 1
    assert second_push.call_count == 2
    assert "alarm has been triggered" in push.call_args.args[0].data["message"]
    assert push.call_args.args[0].data["message"] == sms.call_args.args[0].data["message"]

    hass.states.async_set("sensor.test_alarm", "disarmed")
    await hass.async_block_till_done()
    assert push.call_count == 2
    assert sms.call_count == 1

    # A failed push path must not prevent the independent SMS path.
    push.side_effect = HomeAssistantError("simulated push failure")
    hass.states.async_set("sensor.test_alarm", "alarm_triggered")
    await hass.async_block_till_done()
    assert push.call_count == 3
    assert second_push.call_count == 3
    assert sms.call_count == 2

    # An SMS failure likewise must not prevent a push attempt.
    push.side_effect = None
    sms.side_effect = HomeAssistantError("simulated SMS failure")
    hass.states.async_set("sensor.test_alarm", "disarmed")
    await hass.async_block_till_done()
    hass.states.async_set("sensor.test_alarm", "alarm_triggered")
    await hass.async_block_till_done()
    assert push.call_count == 4
    assert second_push.call_count == 4
    assert sms.call_count == 3
