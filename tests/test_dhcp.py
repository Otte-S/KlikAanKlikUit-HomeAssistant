"""Test DHCP discovery without contacting a physical hub."""

from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import SOURCE_DHCP
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
from homeassistant.loader import async_get_dhcp
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.klikaanklikuit.const import CONF_DISCOVERED_IP, DOMAIN
from custom_components.klikaanklikuit.diagnostics import async_get_config_entry_diagnostics

MAC = "0012a3000123"
DATA = {"mac": MAC, "email": "e@example.com", "password": "secret", "local_ip": ""}


def info(mac=MAC, ip="192.0.2.10"):
    return DhcpServiceInfo(ip=ip, hostname="hub", macaddress=mac)


async def test_home_assistant_loads_dhcp_matcher_from_custom_manifest(hass):
    matchers = await async_get_dhcp(hass)
    assert {"domain": DOMAIN, "macaddress": "0012A3*"} in matchers


@pytest.mark.parametrize(
    "mac,accepted",
    [
        ("0012a2ffffff", False),
        ("0012a3000000", True),
        ("0012a30fffff", True),
        ("0012a3100000", False),
        ("0012a3182fff", False),
        ("0012a3183000", True),
        ("0012a31835ff", True),
        ("0012a3183600", False),
        ("bad", False),
    ],
)
async def test_dhcp_mac_range_filter(hass, mac, accepted):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=info(mac=mac)
    )
    assert result["type"] is (FlowResultType.FORM if accepted else FlowResultType.ABORT)
    if not accepted:
        assert result["reason"] == "not_supported"


@pytest.mark.parametrize("ip", ["", "not an ip", "2001:db8::1"])
async def test_dhcp_rejects_bad_addresses(hass, ip):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=info(ip=ip)
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "not_supported"


async def test_discovered_hub_requires_matching_mac_and_credentials(hass):
    with (
        patch(
            "custom_components.klikaanklikuit.config_flow.IcsClient.async_login", AsyncMock()
        ) as login,
        patch("custom_components.klikaanklikuit.async_setup_entry", AsyncMock(return_value=True)),
    ):
        flow = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_DHCP}, data=info()
        )
        assert flow["type"] is FlowResultType.FORM
        assert flow["step_id"] == "user"
        invalid = await hass.config_entries.flow.async_configure(
            flow["flow_id"], {**DATA, "mac": "0012a3000999"}
        )
        assert invalid["errors"] == {"base": "invalid_input"}
        login.assert_not_awaited()
        result = await hass.config_entries.flow.async_configure(flow["flow_id"], DATA.copy())
        await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == MAC
    assert result["data"][CONF_DISCOVERED_IP] == "192.0.2.10"
    login.assert_awaited_once()


@pytest.mark.parametrize(
    "manual,options", [("", {}), ("192.0.2.30", {}), ("", {"local_ip": "192.0.2.40"})]
)
async def test_dhcp_updates_automatic_ip_without_replacing_manual_ip(hass, manual, options):
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=MAC,
        data={**DATA, "local_ip": manual, CONF_DISCOVERED_IP: "192.0.2.9"},
        options=options,
        version=2,
    )
    entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=info()
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data[CONF_DISCOVERED_IP] == "192.0.2.10"
    assert entry.data["local_ip"] == manual
    assert entry.options == options


async def test_unchanged_dhcp_ip_does_not_reload(hass, mock_client):
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=MAC,
        data={**DATA, CONF_DISCOVERED_IP: "192.0.2.10"},
        version=2,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    with patch.object(hass.config_entries, "async_reload", AsyncMock()) as reload_entry:
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_DHCP}, data=info()
        )
        await hass.async_block_till_done()
    assert result["reason"] == "already_configured"
    reload_entry.assert_not_awaited()


@pytest.mark.parametrize("manual", ["", "192.0.2.30"])
async def test_changed_dhcp_ip_reloads_once_and_redacts_address(hass, mock_client, manual):
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=MAC,
        data={**DATA, "local_ip": manual, CONF_DISCOVERED_IP: "192.0.2.9"},
        version=2,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    with (
        patch.object(hass.config_entries, "async_reload", AsyncMock()) as reload_entry,
        patch.object(hass.config_entries, "async_schedule_reload") as schedule_reload,
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_DHCP}, data=info()
        )
        await hass.async_block_till_done()
    assert result["reason"] == "already_configured"
    reload_entry.assert_awaited_once_with(entry.entry_id)
    schedule_reload.assert_not_called()
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["entry_data"][CONF_DISCOVERED_IP] == "**REDACTED**"


@pytest.mark.parametrize(
    "manual,options,expected",
    [
        ("", {}, "192.0.2.10"),
        ("192.0.2.30", {}, "192.0.2.30"),
        ("192.0.2.30", {"local_ip": "192.0.2.40"}, "192.0.2.40"),
        ("192.0.2.30", {"local_ip": ""}, "192.0.2.10"),
    ],
)
async def test_setup_ip_precedence(hass, mock_client, manual, options, expected):
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=MAC,
        data={**DATA, "local_ip": manual, CONF_DISCOVERED_IP: "192.0.2.10"},
        options=options,
        version=2,
    )
    entry.add_to_hass(hass)
    with patch("custom_components.klikaanklikuit.IcsClient", return_value=mock_client) as factory:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert factory.call_args.args[-1] == expected
