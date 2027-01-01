from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.const import __version__ as HA_VERSION
from packaging.version import Version

if TYPE_CHECKING or Version(HA_VERSION) >= Version("2026.10.0"):
    import probatio as vol
else:
    import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_EMAIL, CONF_MAC, CONF_PASSWORD
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig, TextSelectorType
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo

from .alarm_pin import hash_alarm_pin, valid_pin_verifier
from .api import IcsAuthError, IcsClient, IcsError, normalize_ip, normalize_mac
from .const import (
    CONF_ALARM_PIN,
    CONF_ALARM_PIN_HASH,
    CONF_DISCOVERED_IP,
    CONF_ENABLE_ALARM_CONTROL,
    CONF_LOCAL_IP,
    CONF_SCAN_INTERVAL,
    CONF_SLEEP,
    CONF_SWAP_P1_TARIFFS,
    CONF_TRIES,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_SLEEP,
    DEFAULT_TRIES,
    DOMAIN,
    valid_alarm_pin,
)

USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_MAC): str,
        vol.Required(CONF_EMAIL): str,
        vol.Required(CONF_PASSWORD): str,
        vol.Optional(CONF_LOCAL_IP, default=""): str,
    }
)


def _is_ics2000_mac(mac: str) -> bool:
    """Filter the broader manufacturer OUI using the app's ICS-2000 ranges."""
    value = int(mac, 16)
    return 0x0012A3000000 <= value < 0x0012A3100000 or (0x0012A3183000 <= value < 0x0012A3183600)


class Ics2000ConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 3
    _discovery_mac: str | None = None
    _discovery_ip: str | None = None

    async def async_step_dhcp(self, discovery_info: DhcpServiceInfo) -> ConfigFlowResult:
        """Offer setup for a known ICS-2000 range or update its discovered IP."""
        try:
            mac = normalize_mac(discovery_info.macaddress)
            ip = normalize_ip(discovery_info.ip)
            if not ip or not _is_ics2000_mac(mac):
                return self.async_abort(reason="not_supported")
        except ValueError:
            return self.async_abort(reason="not_supported")
        await self.async_set_unique_id(mac)
        # The entry's update listener schedules the reload; avoid a second one here.
        self._abort_if_unique_id_configured(
            updates={CONF_DISCOVERED_IP: ip}, reload_on_update=False
        )
        self._discovery_mac = mac
        self._discovery_ip = ip
        self.context["title_placeholders"] = {"name": f"ICS-2000 ({mac})"}
        return await self.async_step_user()

    async def _async_validate(self, data: dict[str, Any]) -> None:
        client = IcsClient(
            async_get_clientsession(self.hass),
            data[CONF_MAC],
            data[CONF_EMAIL],
            data[CONF_PASSWORD],
            data.get(CONF_LOCAL_IP, ""),
        )
        await client.async_login()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                mac = normalize_mac(user_input[CONF_MAC])
                user_input[CONF_LOCAL_IP] = normalize_ip(user_input.get(CONF_LOCAL_IP, ""))
                if self._discovery_mac is not None and mac != self._discovery_mac:
                    raise ValueError("MAC does not match the discovered hub")
                await self.async_set_unique_id(mac)
                self._abort_if_unique_id_configured()
                await self._async_validate(user_input)
            except ValueError:
                errors["base"] = "invalid_input"
            except IcsAuthError:
                errors["base"] = "invalid_auth"
            except IcsError:
                errors["base"] = "cannot_connect"
            else:
                user_input[CONF_MAC] = mac
                if self._discovery_ip is not None:
                    user_input[CONF_DISCOVERED_IP] = self._discovery_ip
                return self.async_create_entry(title="KlikAanKlikUit", data=user_input)
        suggested = user_input
        if suggested is None and self._discovery_mac is not None:
            suggested = {CONF_MAC: self._discovery_mac}
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(USER_SCHEMA, suggested),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                mac = normalize_mac(user_input[CONF_MAC])
                data = {
                    **entry.data,
                    CONF_MAC: mac,
                    CONF_EMAIL: user_input[CONF_EMAIL],
                }
                if user_input.get(CONF_PASSWORD):
                    data[CONF_PASSWORD] = user_input[CONF_PASSWORD]
                await self.async_set_unique_id(mac)
                self._abort_if_unique_id_mismatch(reason="wrong_device")
                await self._async_validate(data)
            except ValueError:
                errors["base"] = "invalid_input"
            except IcsAuthError:
                errors["base"] = "invalid_auth"
            except IcsError:
                errors["base"] = "cannot_connect"
            else:
                return self.async_update_reload_and_abort(
                    entry,
                    data_updates={
                        CONF_MAC: mac,
                        CONF_EMAIL: data[CONF_EMAIL],
                        CONF_PASSWORD: data[CONF_PASSWORD],
                    },
                )
        schema = vol.Schema(
            {
                vol.Required(CONF_MAC, default=entry.data[CONF_MAC]): str,
                vol.Required(CONF_EMAIL, default=entry.data[CONF_EMAIL]): str,
                vol.Optional(CONF_PASSWORD): str,
            }
        )
        return self.async_show_form(step_id="reconfigure", data_schema=schema, errors=errors)

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                await self._async_validate({**entry.data, **user_input})
            except IcsAuthError:
                errors["base"] = "invalid_auth"
            except IcsError:
                errors["base"] = "cannot_connect"
            else:
                return self.async_update_reload_and_abort(entry, data_updates=user_input)
        schema = vol.Schema(
            {
                vol.Required(CONF_EMAIL, default=entry.data[CONF_EMAIL]): str,
                vol.Required(CONF_PASSWORD): str,
            }
        )
        return self.async_show_form(step_id="reauth_confirm", data_schema=schema, errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> Ics2000OptionsFlow:

        return Ics2000OptionsFlow()


class Ics2000OptionsFlow(OptionsFlow):
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        options = self.config_entry.options
        if user_input is not None:
            try:
                user_input[CONF_LOCAL_IP] = normalize_ip(user_input.get(CONF_LOCAL_IP, ""))
            except ValueError:
                errors["base"] = "invalid_input"
            pin = user_input.pop(CONF_ALARM_PIN, None)
            if user_input.get(CONF_ENABLE_ALARM_CONTROL):
                verifier = options.get(CONF_ALARM_PIN_HASH)
                legacy_pin = options.get(CONF_ALARM_PIN)
                if pin:
                    if not valid_alarm_pin(pin):
                        errors[CONF_ALARM_PIN] = "invalid_alarm_pin"
                elif not valid_pin_verifier(verifier) and not valid_alarm_pin(legacy_pin):
                    errors[CONF_ALARM_PIN] = "invalid_alarm_pin"
                if not errors:
                    if pin:
                        verifier = await self.hass.async_add_executor_job(hash_alarm_pin, pin)
                    elif not valid_pin_verifier(verifier) and valid_alarm_pin(legacy_pin):
                        verifier = await self.hass.async_add_executor_job(
                            hash_alarm_pin, legacy_pin
                        )
                    user_input[CONF_ALARM_PIN_HASH] = verifier
            if not errors:
                return self.async_create_entry(title="", data=user_input)
        schema = vol.Schema(
            {
                vol.Optional(CONF_TRIES, default=options.get(CONF_TRIES, DEFAULT_TRIES)): vol.All(
                    vol.Coerce(int), vol.Range(min=1, max=5)
                ),
                vol.Optional(CONF_SLEEP, default=options.get(CONF_SLEEP, DEFAULT_SLEEP)): vol.All(
                    vol.Coerce(int), vol.Range(min=0, max=30)
                ),
                vol.Optional(
                    CONF_SCAN_INTERVAL,
                    default=options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
                ): vol.All(vol.Coerce(int), vol.Range(min=5, max=3600)),
                vol.Optional(
                    CONF_LOCAL_IP,
                    default=options.get(
                        CONF_LOCAL_IP, self.config_entry.data.get(CONF_LOCAL_IP, "")
                    ),
                ): str,
                vol.Optional(
                    CONF_SWAP_P1_TARIFFS, default=options.get(CONF_SWAP_P1_TARIFFS, False)
                ): bool,
                vol.Optional(
                    CONF_ENABLE_ALARM_CONTROL, default=options.get(CONF_ENABLE_ALARM_CONTROL, False)
                ): bool,
                vol.Optional(CONF_ALARM_PIN): TextSelector(
                    TextSelectorConfig(type=TextSelectorType.PASSWORD)
                ),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema, errors=errors)
