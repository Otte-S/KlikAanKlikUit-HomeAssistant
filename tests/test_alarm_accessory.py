"""Verify unknown accessory readings never become false flags."""

import pytest

from custom_components.klikaanklikuit.alarm_accessory import read_accessory_flag


@pytest.mark.parametrize(
    ("device_type", "values", "kind"),
    [(16, [39, "bad"], "battery_low"), (16, [39, 1], "unsupported"), (999, [1], "armed")],
)
def test_unknown_flag_remains_unknown(device_type, values, kind):
    assert read_accessory_flag(device_type, values, kind) is None
