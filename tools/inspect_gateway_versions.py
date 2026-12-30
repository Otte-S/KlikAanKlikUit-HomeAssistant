"""Inspect an existing ICS-2000 LAN device-info reply without contacting a hub."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from struct import unpack_from

HEADER_SIZE = 43
DEVICE_INFO_TYPE = 16
VERSION_NAMES = (
    "global_version",
    "settings_version",
    "device_state_version",
    "device_data_version",
    "area_data_version",
    "rule_state_version",
    "rule_data_version",
    "scene_data_version",
)


def read_versions(frame: bytes, *, expected_mac: bytes | None = None) -> dict[str, int]:
    """Return the app-defined home versions from a complete device-info reply header."""
    if len(frame) < HEADER_SIZE:
        raise ValueError("truncated ICS-2000 frame header")
    if frame[2] != DEVICE_INFO_TYPE:
        raise ValueError("expected a device-info reply")
    if expected_mac is not None and frame[3:9] != expected_mac:
        raise ValueError("frame is for a different gateway")
    (payload_size,) = unpack_from("<H", frame, 41)
    if not payload_size or len(frame) != HEADER_SIZE + payload_size:
        raise ValueError("expected a complete device-info reply with a payload")
    return dict(zip(VERSION_NAMES, unpack_from("<8H", frame, 13), strict=True))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reply", type=Path, help="file containing one binary device-info reply")
    parser.add_argument("--mac", help="optionally check the expected gateway MAC address")
    args = parser.parse_args()
    try:
        expected_mac = None
        if args.mac is not None:
            expected_mac = bytes.fromhex(args.mac.replace(":", "").replace("-", ""))
            if len(expected_mac) != 6:
                raise ValueError("expected a six-byte MAC address")
        versions = read_versions(args.reply.read_bytes(), expected_mac=expected_mac)
    except OSError:
        parser.error("could not read the reply file")
    except ValueError as err:
        parser.error(str(err))
    print(json.dumps(versions, indent=2))


if __name__ == "__main__":
    main()
