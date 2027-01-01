from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.klikaanklikuit.alarm_pin import verify_alarm_pin
from custom_components.klikaanklikuit.api import IcsAuthError, IcsError
from custom_components.klikaanklikuit.const import (
    CONF_ALARM_PIN,
    CONF_ALARM_PIN_HASH,
    CONF_ENABLE_ALARM_CONTROL,
    DOMAIN,
)

DATA = {"mac": "00:11:22:33:44:55", "email": "e@example.com", "password": "secret", "local_ip": ""}


async def test_user_flow(hass):
    with (
        patch("custom_components.klikaanklikuit.config_flow.IcsClient.async_login", AsyncMock()),
        patch("custom_components.klikaanklikuit.async_setup_entry", AsyncMock(return_value=True)),
    ):
        flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
        result = await hass.config_entries.flow.async_configure(flow["flow_id"], dict(DATA))
        await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == "001122334455"
    assert result["data"]["mac"] == "001122334455"


@pytest.mark.parametrize(
    "error,expected", [(IcsAuthError(), "invalid_auth"), (IcsError(), "cannot_connect")]
)
async def test_flow_reports_errors(hass, error, expected):
    with (
        patch(
            "custom_components.klikaanklikuit.config_flow.IcsClient.async_login",
            AsyncMock(side_effect=[error, None]),
        ),
        patch("custom_components.klikaanklikuit.async_setup_entry", AsyncMock(return_value=True)),
    ):
        flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
        result = await hass.config_entries.flow.async_configure(flow["flow_id"], dict(DATA))
        assert result["errors"] == {"base": expected}
        result = await hass.config_entries.flow.async_configure(flow["flow_id"], dict(DATA))
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert result["result"].unique_id == "001122334455"


async def test_invalid_mac(hass):
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {**DATA, "mac": "invalid"}
    )
    assert result["errors"] == {"base": "invalid_input"}
    with (
        patch("custom_components.klikaanklikuit.config_flow.IcsClient.async_login", AsyncMock()),
        patch("custom_components.klikaanklikuit.async_setup_entry", AsyncMock(return_value=True)),
    ):
        result = await hass.config_entries.flow.async_configure(flow["flow_id"], dict(DATA))
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_duplicate_mac_formats(hass):
    entry = MockConfigEntry(domain=DOMAIN, data=DATA, unique_id="001122334455", version=2)
    entry.add_to_hass(hass)
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], dict(DATA))
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_options_flow_uses_readonly_config_entry_and_can_clear_setup_ip(hass):
    entry = MockConfigEntry(domain=DOMAIN, data={**DATA, "local_ip": "10.0.0.2"}, version=2)
    entry.add_to_hass(hass)
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        flow["flow_id"], {"tries": 2, "sleep": 0, "scan_interval": 30, "local_ip": ""}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["local_ip"] == ""
    assert entry.options[CONF_ENABLE_ALARM_CONTROL] is False


@pytest.mark.parametrize("pin", ["", "abcde", "123", "１２３４", "123456789"])
async def test_enabling_alarm_control_requires_a_valid_pin(hass, pin):
    entry = MockConfigEntry(domain=DOMAIN, data=DATA, version=2)
    entry.add_to_hass(hass)
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        flow["flow_id"], {CONF_ENABLE_ALARM_CONTROL: True, CONF_ALARM_PIN: pin}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_ALARM_PIN: "invalid_alarm_pin"}
    assert CONF_ENABLE_ALARM_CONTROL not in entry.options
    result = await hass.config_entries.options.async_configure(
        flow["flow_id"], {CONF_ENABLE_ALARM_CONTROL: True, CONF_ALARM_PIN: "1234"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert CONF_ALARM_PIN not in entry.options
    assert await hass.async_add_executor_job(
        verify_alarm_pin, "1234", entry.options[CONF_ALARM_PIN_HASH]
    )


async def test_alarm_options_keep_pin_when_enabled_and_clear_it_when_disabled(hass):
    entry = MockConfigEntry(domain=DOMAIN, data=DATA, version=2)
    entry.add_to_hass(hass)
    for enabled, pin in [(True, "01234"), (True, ""), (False, "")]:
        flow = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            flow["flow_id"], {CONF_ENABLE_ALARM_CONTROL: enabled, CONF_ALARM_PIN: pin}
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert entry.options[CONF_ENABLE_ALARM_CONTROL] is enabled
        assert CONF_ALARM_PIN not in entry.options
        if enabled:
            assert await hass.async_add_executor_job(
                verify_alarm_pin, "01234", entry.options[CONF_ALARM_PIN_HASH]
            )
        else:
            assert CONF_ALARM_PIN_HASH not in entry.options


async def test_changing_alarm_pin_replaces_verifier(hass):
    entry = MockConfigEntry(domain=DOMAIN, data=DATA, version=3)
    entry.add_to_hass(hass)
    for pin in ("01234", "56789"):
        flow = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            flow["flow_id"], {CONF_ENABLE_ALARM_CONTROL: True, CONF_ALARM_PIN: pin}
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
    assert CONF_ALARM_PIN not in entry.options
    assert await hass.async_add_executor_job(
        verify_alarm_pin, "56789", entry.options[CONF_ALARM_PIN_HASH]
    )
    assert not await hass.async_add_executor_job(
        verify_alarm_pin, "01234", entry.options[CONF_ALARM_PIN_HASH]
    )


async def test_options_migrates_legacy_pin_before_entry_is_loaded(hass):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=DATA,
        version=2,
        options={CONF_ENABLE_ALARM_CONTROL: True, CONF_ALARM_PIN: "01234"},
    )
    entry.add_to_hass(hass)
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        flow["flow_id"], {CONF_ENABLE_ALARM_CONTROL: True, CONF_ALARM_PIN: ""}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert CONF_ALARM_PIN not in entry.options
    assert await hass.async_add_executor_job(
        verify_alarm_pin, "01234", entry.options[CONF_ALARM_PIN_HASH]
    )


async def test_options_invalid_ip_can_be_corrected(hass):
    entry = MockConfigEntry(domain=DOMAIN, data=DATA, version=2)
    entry.add_to_hass(hass)
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        flow["flow_id"], {"local_ip": "invalid"}
    )
    assert result["errors"] == {"base": "invalid_input"}
    result = await hass.config_entries.options.async_configure(
        flow["flow_id"], {"local_ip": "10.0.0.2"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["local_ip"] == "10.0.0.2"


@pytest.mark.parametrize(
    ("source", "error", "expected"),
    [
        ("reconfigure", IcsAuthError(), "invalid_auth"),
        ("reconfigure", IcsError(), "cannot_connect"),
        ("reauth", IcsAuthError(), "invalid_auth"),
        ("reauth", IcsError(), "cannot_connect"),
    ],
)
async def test_entry_flows_recover_after_error(hass, source, error, expected):
    entry = MockConfigEntry(domain=DOMAIN, data=DATA, unique_id="001122334455", version=2)
    entry.add_to_hass(hass)
    with (
        patch(
            "custom_components.klikaanklikuit.config_flow.IcsClient.async_login",
            AsyncMock(side_effect=[error, None]),
        ),
        patch(
            "homeassistant.config_entries.ConfigEntries.async_reload", AsyncMock(return_value=True)
        ),
    ):
        kwargs = {"context": {"source": source, "entry_id": entry.entry_id}}
        if source == "reauth":
            kwargs["data"] = DATA
        flow = await hass.config_entries.flow.async_init(DOMAIN, **kwargs)
        user_input = {"email": "new@example.com", "password": "new"}
        if source == "reconfigure":
            user_input["mac"] = DATA["mac"]
        result = await hass.config_entries.flow.async_configure(flow["flow_id"], user_input)
        assert result["errors"] == {"base": expected}
        result = await hass.config_entries.flow.async_configure(flow["flow_id"], user_input)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == (
        "reconfigure_successful" if source == "reconfigure" else "reauth_successful"
    )
    assert entry.data["password"] == "new"


async def test_reconfigure_invalid_mac_can_be_corrected(hass):
    entry = MockConfigEntry(domain=DOMAIN, data=DATA, unique_id="001122334455", version=2)
    entry.add_to_hass(hass)
    with (
        patch("custom_components.klikaanklikuit.config_flow.IcsClient.async_login", AsyncMock()),
        patch(
            "homeassistant.config_entries.ConfigEntries.async_reload", AsyncMock(return_value=True)
        ),
    ):
        flow = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": "reconfigure", "entry_id": entry.entry_id}
        )
        result = await hass.config_entries.flow.async_configure(
            flow["flow_id"], {"mac": "bad", "email": DATA["email"]}
        )
        assert result["errors"] == {"base": "invalid_input"}
        result = await hass.config_entries.flow.async_configure(
            flow["flow_id"], {"mac": DATA["mac"], "email": DATA["email"]}
        )
    assert result["reason"] == "reconfigure_successful"


async def test_reconfigure_rejects_a_different_hub(hass):
    entry = MockConfigEntry(domain=DOMAIN, data=DATA, unique_id="001122334455", version=2)
    entry.add_to_hass(hass)
    with patch(
        "custom_components.klikaanklikuit.config_flow.IcsClient.async_login", AsyncMock()
    ) as login:
        flow = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": "reconfigure", "entry_id": entry.entry_id}
        )
        result = await hass.config_entries.flow.async_configure(
            flow["flow_id"], {"mac": "aa:bb:cc:dd:ee:ff", "email": DATA["email"]}
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_device"
    login.assert_not_awaited()
    assert entry.data == DATA


async def test_reconfigure_flow_updates_config_in_place(hass):
    entry = MockConfigEntry(domain=DOMAIN, data=DATA, unique_id="001122334455", version=2)
    entry.add_to_hass(hass)
    with (
        patch("custom_components.klikaanklikuit.config_flow.IcsClient.async_login", AsyncMock()),
        patch(
            "homeassistant.config_entries.ConfigEntries.async_reload", AsyncMock(return_value=True)
        ),
    ):
        flow = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": "reconfigure", "entry_id": entry.entry_id}
        )
        result = await hass.config_entries.flow.async_configure(
            flow["flow_id"], {"mac": DATA["mac"], "email": "new@example.com"}
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data["email"] == "new@example.com"
    assert entry.data["password"] == DATA["password"]


async def test_reauthentication_updates_credentials(hass):
    entry = MockConfigEntry(domain=DOMAIN, data=DATA, unique_id="001122334455", version=2)
    entry.add_to_hass(hass)
    with (
        patch("custom_components.klikaanklikuit.config_flow.IcsClient.async_login", AsyncMock()),
        patch(
            "homeassistant.config_entries.ConfigEntries.async_reload", AsyncMock(return_value=True)
        ),
    ):
        flow = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": "reauth", "entry_id": entry.entry_id}, data=DATA
        )
        result = await hass.config_entries.flow.async_configure(
            flow["flow_id"], {"email": "new@example.com", "password": "new"}
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data["password"] == "new"
    assert entry.data["mac"] == DATA["mac"]
