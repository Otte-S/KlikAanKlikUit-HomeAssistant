"""Check a hub acknowledgement using injected cloud submit and status callbacks.

An ACK confirms a request, never the state of an alarm or other device.
"""

from __future__ import annotations

import asyncio
import math
from collections.abc import Awaitable, Callable
from struct import unpack_from

HEADER_SIZE = 43
_ACK = 252
_NACK = 253
_MAX_TRACKING_ID = 2**63 - 1


class TrackingError(Exception):
    """The request did not get a verified gateway acknowledgement."""


class TrackingRejected(TrackingError):
    """The cloud or gateway reported rejection or termination."""


class TrackingTimedOut(TrackingError):
    """Completion is unknown; do not assume rejection or resubmit automatically."""


class TrackingProtocolError(TrackingError):
    """The reply does not match the tracked command protocol."""


def _tracking_id(reply: object) -> int:
    if not isinstance(reply, list) or not reply:
        raise TrackingProtocolError("Cloud submission did not return a tracking ID")
    value = reply[0]
    if isinstance(value, str) and len(value) <= 19 and value.isascii() and value.isdecimal():
        value = int(value)
    if type(value) is not int or not 0 < value <= _MAX_TRACKING_ID:
        raise TrackingProtocolError("Invalid cloud tracking ID")
    return value


def _check_ack(reply: list[object], expected_mac: bytes) -> None:
    if len(reply) < 2 or not isinstance(reply[1], str):
        raise TrackingProtocolError("Confirmed cloud status lacked a gateway reply")
    try:
        frame = bytes.fromhex(reply[1])
    except ValueError:
        raise TrackingProtocolError("Gateway reply was not valid hex") from None
    if len(frame) < HEADER_SIZE or len(frame) != HEADER_SIZE + unpack_from("<H", frame, 41)[0]:
        raise TrackingProtocolError("Gateway reply had an invalid frame length")
    if frame[3:9] != expected_mac:
        raise TrackingProtocolError("Gateway reply did not match the configured hub")
    if frame[2] == _NACK:
        raise TrackingRejected("Gateway rejected the request")
    if frame[2] != _ACK:
        raise TrackingProtocolError("Gateway reply was not an acknowledgement")


async def submit_and_confirm(
    submit: Callable[[], Awaitable[object]],
    check: Callable[[int], Awaitable[object]],
    *,
    expected_mac: bytes,
    deadline_seconds: float = 35,
    poll_interval: float = 2,
) -> int:
    """Submit once and poll that ticket for a matching ACK; never retry the submit."""
    if len(expected_mac) != 6:
        raise ValueError("An expected six-byte gateway MAC is required")
    if not math.isfinite(deadline_seconds) or deadline_seconds <= 0:
        raise ValueError("The deadline must be positive and finite")
    if not math.isfinite(poll_interval) or poll_interval < 0:
        raise ValueError("The poll interval must be nonnegative and finite")

    try:
        async with asyncio.timeout(deadline_seconds):
            ticket = _tracking_id(await submit())
            while True:
                reply = await check(ticket)
                if not isinstance(reply, list) or not reply:
                    raise TrackingProtocolError("Invalid cloud tracking response")
                status = reply[0]
                if status == "pending":
                    await asyncio.sleep(poll_interval)
                elif status == "confirmed":
                    _check_ack(reply, expected_mac)
                    return ticket
                elif status in ("rejected", "terminated"):
                    raise TrackingRejected("Cloud reported rejection or termination")
                elif status == "timeout":
                    raise TrackingTimedOut("Cloud reported a timeout; request outcome is unknown")
                else:
                    raise TrackingProtocolError("Unrecognized cloud tracking status")
    except TimeoutError:
        raise TrackingTimedOut("No gateway acknowledgement; request outcome is unknown") from None
