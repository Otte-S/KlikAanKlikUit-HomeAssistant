"""Exercise the offline version inspector on a synthetic gateway-info reply."""

import pytest

from tools.inspect_gateway_versions import read_versions

MAC = bytes.fromhex("001122334455")
# APK 5.1.2 specifies eight little-endian 16-bit values starting at byte 13.
# The single payload byte is synthetic; the inspector never interprets it.
REPLY = bytes.fromhex(
    "010010001122334455"  # Frame/type and test MAC
    "00000000"  # Header bytes 9–12
    "01000201ff80ffff000033338709ff00"  # Versions
    "000000000000000000000000"  # Header bytes 29–40
    "0100"  # Payload length
    "ab"  # Uninterpreted payload
)


def test_read_all_home_versions_from_header():
    assert read_versions(REPLY, expected_mac=MAC) == {
        "global_version": 1,
        "settings_version": 0x0102,
        "device_state_version": 0x80FF,
        "device_data_version": 0xFFFF,
        "area_data_version": 0,
        "rule_state_version": 0x3333,
        "rule_data_version": 0x0987,
        "scene_data_version": 0x00FF,
    }


@pytest.mark.parametrize(
    ("reply", "mac", "message"),
    [
        (REPLY[:42], MAC, "truncated ICS-2000 frame header"),
        (REPLY[:-1], MAC, "complete device-info reply"),
        (REPLY + b"\x00", MAC, "complete device-info reply"),
        (REPLY[:41] + b"\x00\x00", MAC, "reply with a payload"),
        (REPLY[:2] + b"\xfc" + REPLY[3:], MAC, "expected a device-info reply"),
        (REPLY, bytes.fromhex("aabbccddeeff"), "different gateway"),
    ],
)
def test_reject_frames_that_cannot_provide_a_version_snapshot(reply, mac, message):
    with pytest.raises(ValueError, match=message):
        read_versions(reply, expected_mac=mac)
