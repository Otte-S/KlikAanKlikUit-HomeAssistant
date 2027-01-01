"""Test alarm PIN storage, migration, and fail-closed verification."""

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.klikaanklikuit import async_migrate_entry
from custom_components.klikaanklikuit.alarm_pin import (
    hash_alarm_pin,
    valid_pin_verifier,
    verify_alarm_pin,
)
from custom_components.klikaanklikuit.const import (
    CONF_ALARM_PIN,
    CONF_ALARM_PIN_HASH,
    CONF_ENABLE_ALARM_CONTROL,
    DOMAIN,
)


async def test_pin_verifier_is_salted_and_checks_exact_pin(hass):
    first = await hass.async_add_executor_job(hash_alarm_pin, "01234")
    second = await hass.async_add_executor_job(hash_alarm_pin, "01234")
    assert first != second
    assert valid_pin_verifier(first)
    assert await hass.async_add_executor_job(verify_alarm_pin, "01234", first)
    assert not await hass.async_add_executor_job(verify_alarm_pin, "1234", first)


@pytest.mark.parametrize("value", [None, "", "bad", "pbkdf2_sha256$999999999$x$y", 123])
async def test_invalid_verifier_fails_closed(hass, value):
    assert not valid_pin_verifier(value)
    assert not await hass.async_add_executor_job(verify_alarm_pin, "1234", value)


async def test_invalid_pin_is_not_hashed(hass):
    with pytest.raises(ValueError, match="Invalid alarm PIN"):
        await hass.async_add_executor_job(hash_alarm_pin, "nope")


@pytest.mark.parametrize("enabled,legacy_pin", [(True, "01234"), (False, "01234"), (True, "bad")])
async def test_migrate_plaintext_pin_without_exposing_or_changing_other_options(
    hass, enabled, legacy_pin
):
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        data={"mac": "001122334455"},
        options={CONF_ENABLE_ALARM_CONTROL: enabled, CONF_ALARM_PIN: legacy_pin, "tries": 3},
    )
    entry.add_to_hass(hass)
    assert await async_migrate_entry(hass, entry)
    assert entry.version == 3
    assert CONF_ALARM_PIN not in entry.options
    assert entry.options["tries"] == 3
    if enabled and legacy_pin == "01234":
        verifier = entry.options[CONF_ALARM_PIN_HASH]
        assert await hass.async_add_executor_job(verify_alarm_pin, legacy_pin, verifier)
    else:
        assert CONF_ALARM_PIN_HASH not in entry.options
    saved = dict(entry.options)
    assert await async_migrate_entry(hass, entry)
    assert entry.options == saved


async def test_migrate_preserves_valid_existing_verifier(hass):
    verifier = await hass.async_add_executor_job(hash_alarm_pin, "1234")
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        data={"mac": "001122334455"},
        options={
            CONF_ENABLE_ALARM_CONTROL: True,
            CONF_ALARM_PIN: "9999",
            CONF_ALARM_PIN_HASH: verifier,
        },
    )
    entry.add_to_hass(hass)
    assert await async_migrate_entry(hass, entry)
    assert CONF_ALARM_PIN not in entry.options
    assert entry.options[CONF_ALARM_PIN_HASH] == verifier


async def test_unknown_future_entry_version_is_not_migrated(hass):
    entry = MockConfigEntry(domain=DOMAIN, version=4, data={"mac": "001122334455"})
    entry.add_to_hass(hass)
    assert not await async_migrate_entry(hass, entry)
    assert entry.version == 4
